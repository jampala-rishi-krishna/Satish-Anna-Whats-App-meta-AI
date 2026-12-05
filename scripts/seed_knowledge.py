"""Seed / refresh the H2H knowledge base and embeddings (idempotent; re-embeds changed docs).

Usage: python scripts/seed_knowledge.py [--reembed | --reingest-all]

  (default)       insert/update seed documents; documents whose chunks were embedded by a
                  different embedding model/dimension are re-embedded automatically
  --reembed       re-embed every document whose chunks don't match the current embedder
                  (run after changing EMBEDDING_PROVIDER / EMBEDDING_MODEL or migrating)
  --reingest-all  re-chunk and re-embed every active document
"""

from __future__ import annotations

import argparse
import asyncio

import _bootstrap  # noqa: F401
from sqlalchemy import func, select

from app.core.config import get_settings
from app.database.init_db import seed_knowledge
from app.database.session import dispose_engine, get_session_factory
from app.models import KnowledgeChunk, KnowledgeDocument
from app.services.knowledge.embeddings import build_embedder
from app.services.knowledge.ingestion import KnowledgeIngestionService


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reingest-all", action="store_true", help="Re-chunk and re-embed every active document")
    parser.add_argument("--reembed", action="store_true",
                        help="Re-embed documents whose chunks were embedded by another model/dimension")
    args = parser.parse_args()
    embedder = build_embedder(get_settings())
    try:
        async with get_session_factory()() as session:
            written = await seed_knowledge(session, embedder)
            service = KnowledgeIngestionService(session, embedder)
            if args.reingest_all:
                _, written = await service.ingest()
            elif args.reembed:
                _, extra = await service.reembed_stale()
                written += extra
            stale = len(await service.stale_document_ids())
            docs = await session.scalar(select(func.count()).select_from(KnowledgeDocument))
            chunks = await session.scalar(select(func.count()).select_from(KnowledgeChunk))
            print(f"Knowledge: {docs} documents, {chunks} chunks ({written} chunks written now, "
                  f"embedder={embedder.name}, stale documents remaining={stale}).")
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
