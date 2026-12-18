from __future__ import annotations

import hashlib
import logging
import math
import re

import httpx

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

EMBEDDING_DIM = 1536
_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def deterministic_local_embedding(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """Deterministic unit-normalized hashed bag-of-ngrams vector for offline/mock tests."""
    vec = [0.0] * dim
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return vec

    features = list(tokens) + [f"{a}_{b}" for a, b in zip(tokens, tokens[1:], strict=False)]
    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "big")
        bucket = val % dim
        sign = 1.0 if ((val >> 16) & 1) == 0 else -1.0
        vec[bucket] += sign

    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class EmbeddingClient:
    """Calls LiteLLM OpenAI-compatible embeddings endpoint with local mock fallback."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self._settings.use_mock_llm:
            return [deterministic_local_embedding(t) for t in texts]

        url = f"{self._settings.litellm_base_url.rstrip('/')}/embeddings"
        headers = {"Authorization": f"Bearer {self._settings.litellm_api_key}"}
        payload = {"model": self._settings.model_embedding, "input": texts}
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()["data"]
                data.sort(key=lambda item: item["index"])
                return [item["embedding"] for item in data]
        except Exception as exc:
            logger.warning(
                "LiteLLM embeddings unavailable (%s); falling back to deterministic local vectors.",
                exc,
            )
            return [deterministic_local_embedding(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        vectors = await self.embed_texts([text])
        return vectors[0] if vectors else [0.0] * EMBEDDING_DIM
