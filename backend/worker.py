"""arq ingestion worker for async document chunking and pgvector indexing."""
from __future__ import annotations

import logging
from typing import Any

from arq.connections import RedisSettings

from app.config import get_settings
from app.rag.retriever import get_retriever

logger = logging.getLogger(__name__)


async def ingest_document_job(
    ctx: dict[str, Any],
    *,
    title: str,
    source: str,
    owner: str,
    allowed_roles: list[str],
    content: str,
    classification: str = "internal",
    doc_id: str | None = None,
) -> dict[str, Any]:
    """Background arq task: structure-aware chunking -> embeddings -> pgvector upsert."""
    retriever = get_retriever()
    result = await retriever.ingest_document(
        title=title,
        source=source,
        owner=owner,
        allowed_roles=allowed_roles,
        content=content,
        classification=classification,
        doc_id=doc_id,
    )
    logger.info("Indexed document %s (%s chunks)", result["id"], result["chunk_count"])
    return result


async def startup(ctx: dict[str, Any]) -> None:
    retriever = get_retriever()
    await retriever.ensure_seeded()
    logger.info("Ingestion worker ready and seed documents indexed.")


class WorkerSettings:
    functions = [ingest_document_job]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    max_jobs = 10
    job_timeout = 300
