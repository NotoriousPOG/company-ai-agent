from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from sqlalchemy import select, text

from app.auth import UserIdentity
from app.config import Settings, get_settings
from app.db import DocumentChunkRecord, DocumentRecord, get_session_factory
from app.guardrails.injection import sanitize_untrusted_text
from app.rag.chunking import structure_aware_chunk
from app.rag.embeddings import EmbeddingClient, cosine_similarity
from app.rag.seed_data import SEED_DOCUMENTS

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[a-z0-9_]+")
_STOP_WORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
        "for", "from", "get", "how", "i", "in", "is", "it", "many", "me", "my",
        "of", "on", "or", "show", "that", "the", "their", "this", "to", "what",
        "when", "where", "which", "who", "why", "with", "you",
    }
)
_RRF_K = 60.0
_STRONG_SCORE_THRESHOLD = 0.015


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    document_id: str
    title: str
    source: str
    section_heading: str
    content: str
    allowed_roles: list[str]
    score: float
    vector_score: float
    fts_score: float
    injection_flags: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RetrievalResult:
    chunks: list[RetrievedChunk]
    strong_match: bool
    top_score: float
    filtered_out_by_acl: int = 0


@dataclass
class _MemDoc:
    id: str
    title: str
    source: str
    owner: str
    allowed_roles: list[str]
    classification: str
    status: str = "indexed"


@dataclass
class _MemChunk:
    id: str
    document_id: str
    title: str
    source: str
    chunk_index: int
    section_heading: str
    content: str
    allowed_roles: list[str]
    embedding: list[float]


def _lexical_score(query: str, text_body: str) -> float:
    q_tokens = {t for t in _WORD_RE.findall(query.lower()) if t not in _STOP_WORDS and len(t) > 1}
    if not q_tokens:
        return 0.0
    doc_tokens = [t for t in _WORD_RE.findall(text_body.lower()) if t not in _STOP_WORDS and len(t) > 1]
    if not doc_tokens:
        return 0.0
    doc_set = set(doc_tokens)
    overlap = q_tokens.intersection(doc_set)
    if not overlap:
        return 0.0
    coverage = len(overlap) / len(q_tokens)
    tf_boost = sum(doc_tokens.count(tok) for tok in overlap) / max(len(doc_tokens), 1)
    return round(coverage + min(tf_boost, 0.05), 6)


class HybridRetriever:
    """Role-filtered hybrid retrieval (vector + FTS + RRF rerank -> top-5).

    Enforces document/chunk ACLs BEFORE the LLM sees any chunk.
    Uses Postgres+pgvector when reachable, with an exact-parity in-memory index
    for local development and fast offline unit/eval tests.
    """

    def __init__(self, settings: Settings | None = None, *, use_memory_only: bool = False) -> None:
        self._settings = settings or get_settings()
        self._embedder = EmbeddingClient(self._settings)
        self._use_memory_only = use_memory_only
        self._docs: dict[str, _MemDoc] = {}
        self._chunks: list[_MemChunk] = []
        self._seeded = False

    async def ensure_seeded(self) -> None:
        if self._seeded:
            return
        self._seeded = True
        for doc in SEED_DOCUMENTS:
            await self.ingest_document(
                doc_id=doc.id,
                title=doc.title,
                source=doc.source,
                owner=doc.owner,
                allowed_roles=doc.allowed_roles,
                classification=doc.classification,
                content=doc.content,
            )

    async def ingest_document(
        self,
        *,
        title: str,
        source: str,
        owner: str,
        allowed_roles: list[str],
        content: str,
        classification: str = "internal",
        doc_id: str | None = None,
    ) -> dict[str, Any]:
        normalized_roles = sorted({r.lower() for r in allowed_roles if r.strip()})
        if not normalized_roles:
            raise ValueError("Document must specify at least one allowed_role.")

        final_id = doc_id or f"doc-{uuid4().hex[:10]}"
        drafts = structure_aware_chunk(content)
        embeddings = await self._embedder.embed_texts(
            [f"{title} - {d.section_heading}\n{d.content}" for d in drafts]
        )

        # Update in-memory index
        self._docs[final_id] = _MemDoc(
            id=final_id,
            title=title,
            source=source,
            owner=owner,
            allowed_roles=normalized_roles,
            classification=classification,
        )
        self._chunks = [c for c in self._chunks if c.document_id != final_id]
        for draft, emb in zip(drafts, embeddings, strict=True):
            self._chunks.append(
                _MemChunk(
                    id=f"{final_id}-c{draft.chunk_index}",
                    document_id=final_id,
                    title=title,
                    source=source,
                    chunk_index=draft.chunk_index,
                    section_heading=draft.section_heading,
                    content=draft.content,
                    allowed_roles=normalized_roles,
                    embedding=emb,
                )
            )

        # Best-effort persist to Postgres+pgvector when DB is active
        if not self._use_memory_only:
            try:
                async with get_session_factory()() as session:
                    existing = await session.get(DocumentRecord, final_id)
                    if existing is None:
                        session.add(
                            DocumentRecord(
                                id=final_id,
                                title=title,
                                source=source,
                                owner=owner,
                                allowed_roles=normalized_roles,
                                classification=classification,
                                status="indexed",
                            )
                        )
                    else:
                        existing.title = title
                        existing.source = source
                        existing.owner = owner
                        existing.allowed_roles = normalized_roles
                        existing.classification = classification
                        existing.status = "indexed"
                    await session.execute(
                        text("DELETE FROM document_chunks WHERE document_id = :doc_id"),
                        {"doc_id": final_id},
                    )
                    for draft, emb in zip(drafts, embeddings, strict=True):
                        session.add(
                            DocumentChunkRecord(
                                id=f"{final_id}-c{draft.chunk_index}",
                                document_id=final_id,
                                chunk_index=draft.chunk_index,
                                section_heading=draft.section_heading,
                                content=draft.content,
                                allowed_roles=normalized_roles,
                                embedding=emb,
                                metadata_json={"title": title, "source": source},
                            )
                        )
                    await session.commit()
            except Exception as exc:
                logger.debug("Postgres ingest skipped (using in-memory index): %s", exc)

        return {
            "id": final_id,
            "title": title,
            "source": source,
            "owner": owner,
            "allowed_roles": normalized_roles,
            "classification": classification,
            "chunk_count": len(drafts),
            "status": "indexed",
        }

    async def list_documents(self, user: UserIdentity) -> list[dict[str, Any]]:
        await self.ensure_seeded()
        docs: list[dict[str, Any]] = []
        for doc in self._docs.values():
            if user.has_role("admin") or user.has_any_role(doc.allowed_roles):
                chunk_count = sum(1 for c in self._chunks if c.document_id == doc.id)
                docs.append(
                    {
                        "id": doc.id,
                        "title": doc.title,
                        "source": doc.source,
                        "owner": doc.owner,
                        "allowed_roles": doc.allowed_roles,
                        "classification": doc.classification,
                        "status": doc.status,
                        "chunk_count": chunk_count,
                    }
                )
        return docs

    async def retrieve(
        self,
        *,
        query: str,
        user: UserIdentity,
        top_k: int = 5,
    ) -> RetrievalResult:
        """Role-filtered hybrid search (vector + FTS -> RRF rerank -> top-k)."""
        await self.ensure_seeded()
        query_embedding = await self._embedder.embed_query(query)

        if not self._use_memory_only:
            pg_result = await self._retrieve_postgres(
                query=query,
                query_embedding=query_embedding,
                user=user,
                top_k=top_k,
            )
            if pg_result is not None:
                return pg_result

        return self._retrieve_memory(
            query=query,
            query_embedding=query_embedding,
            user=user,
            top_k=top_k,
        )

    async def _retrieve_postgres(
        self,
        *,
        query: str,
        query_embedding: list[float],
        user: UserIdentity,
        top_k: int,
    ) -> RetrievalResult | None:
        try:
            async with get_session_factory()() as session:
                is_admin = user.has_role("admin")
                roles = list(user.roles)
                emb_literal = "[" + ",".join(f"{x:.6f}" for x in query_embedding) + "]"
                sql = text(
                    """
                    WITH eligible AS (
                        SELECT
                            c.id,
                            c.document_id,
                            d.title,
                            d.source,
                            c.section_heading,
                            c.content,
                            c.allowed_roles,
                            1.0 - (c.embedding <=> CAST(:embedding AS vector)) AS vec_score,
                            ts_rank_cd(c.content_tsv, plainto_tsquery('english', :query)) AS fts_score
                        FROM document_chunks c
                        JOIN documents d ON d.id = c.document_id
                        WHERE (:is_admin = true OR c.allowed_roles && CAST(:roles AS text[]))
                    ),
                    ranked AS (
                        SELECT *,
                            ROW_NUMBER() OVER (ORDER BY vec_score DESC) AS vec_rank,
                            ROW_NUMBER() OVER (ORDER BY fts_score DESC) AS fts_rank
                        FROM eligible
                    )
                    SELECT
                        id, document_id, title, source, section_heading, content,
                        allowed_roles, vec_score, fts_score,
                        (1.0 / (60.0 + vec_rank)) + (1.0 / (60.0 + fts_rank)) AS rrf_score
                    FROM ranked
                    WHERE vec_score > 0.05 OR fts_score > 0.0
                    ORDER BY rrf_score DESC
                    LIMIT :top_k
                    """
                )
                rows = (
                    await session.execute(
                        sql,
                        {
                            "embedding": emb_literal,
                            "query": query,
                            "is_admin": is_admin,
                            "roles": roles,
                            "top_k": top_k,
                        },
                    )
                ).mappings().all()

                if not rows:
                    # Check if table is empty (not yet migrated/seeded in Postgres)
                    count_res = await session.execute(select(DocumentRecord.id).limit(1))
                    if count_res.first() is None:
                        return None

                chunks: list[RetrievedChunk] = []
                for row in rows:
                    cleaned, flags = sanitize_untrusted_text(row["content"])
                    chunks.append(
                        RetrievedChunk(
                            chunk_id=row["id"],
                            document_id=row["document_id"],
                            title=row["title"],
                            source=row["source"],
                            section_heading=row["section_heading"],
                            content=cleaned,
                            allowed_roles=list(row["allowed_roles"]),
                            score=float(row["rrf_score"]),
                            vector_score=float(row["vec_score"]),
                            fts_score=float(row["fts_score"]),
                            injection_flags=flags,
                        )
                    )
                top_score = chunks[0].score if chunks else 0.0
                strong = bool(
                    chunks
                    and (chunks[0].fts_score >= 0.05 or chunks[0].vector_score >= 0.28)
                    and top_score >= _STRONG_SCORE_THRESHOLD
                )
                return RetrievalResult(chunks=chunks, strong_match=strong, top_score=top_score)
        except Exception as exc:
            logger.debug("Postgres hybrid retrieval unavailable (%s); using in-memory index.", exc)
            return None

    def _retrieve_memory(
        self,
        *,
        query: str,
        query_embedding: list[float],
        user: UserIdentity,
        top_k: int,
    ) -> RetrievalResult:
        # Step 1: Role-filter BEFORE scoring or showing anything to the model.
        eligible: list[_MemChunk] = []
        filtered_out = 0
        for chunk in self._chunks:
            if user.has_any_role(chunk.allowed_roles):
                eligible.append(chunk)
            else:
                filtered_out += 1

        if not eligible:
            return RetrievalResult(chunks=[], strong_match=False, top_score=0.0, filtered_out_by_acl=filtered_out)

        scored: list[tuple[_MemChunk, float, float]] = []
        for chunk in eligible:
            vec_score = cosine_similarity(query_embedding, chunk.embedding)
            fts_score = _lexical_score(query, f"{chunk.title} {chunk.section_heading} {chunk.content}")
            scored.append((chunk, vec_score, fts_score))

        vec_order = sorted(scored, key=lambda x: x[1], reverse=True)
        fts_order = sorted(scored, key=lambda x: x[2], reverse=True)
        vec_ranks = {item[0].id: rank for rank, item in enumerate(vec_order, start=1)}
        fts_ranks = {item[0].id: rank for rank, item in enumerate(fts_order, start=1)}

        fused: list[RetrievedChunk] = []
        for chunk, vec_score, fts_score in scored:
            if vec_score <= 0.05 and fts_score <= 0.0:
                continue
            rrf = (1.0 / (_RRF_K + vec_ranks[chunk.id])) + (1.0 / (_RRF_K + fts_ranks[chunk.id]))
            cleaned, flags = sanitize_untrusted_text(chunk.content)
            fused.append(
                RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    title=chunk.title,
                    source=chunk.source,
                    section_heading=chunk.section_heading,
                    content=cleaned,
                    allowed_roles=chunk.allowed_roles,
                    score=round(rrf, 6),
                    vector_score=round(vec_score, 4),
                    fts_score=round(fts_score, 4),
                    injection_flags=flags,
                )
            )

        fused.sort(key=lambda c: (c.score, c.fts_score, c.vector_score), reverse=True)
        top_chunks = fused[:top_k]
        top_score = top_chunks[0].score if top_chunks else 0.0
        strong = bool(
            top_chunks
            and (top_chunks[0].fts_score >= 0.42 or top_chunks[0].vector_score >= 0.42)
            and top_score >= _STRONG_SCORE_THRESHOLD
        )
        return RetrievalResult(
            chunks=top_chunks,
            strong_match=strong,
            top_score=top_score,
            filtered_out_by_acl=filtered_out,
        )


_retriever: HybridRetriever | None = None


def get_retriever(*, use_memory_only: bool = False) -> HybridRetriever:
    global _retriever
    if _retriever is None:
        _retriever = HybridRetriever(use_memory_only=use_memory_only)
    return _retriever
