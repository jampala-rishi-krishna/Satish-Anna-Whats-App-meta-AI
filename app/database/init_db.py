"""Idempotent database initialisation and seeding (safe to run repeatedly)."""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.logging import get_logger
from app.database import seed_data
from app.models import Base, Branch, Business, ProductService
from app.services.knowledge.embeddings import EmbeddingProvider
from app.services.knowledge.ingestion import KnowledgeIngestionService

logger = get_logger(__name__)


async def create_all(engine: AsyncEngine) -> None:
    """Create tables directly (tests / quick local dev). Production uses Alembic."""
    async with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)


async def seed_business(session: AsyncSession) -> Business:
    """Insert H2H business, branches and services. Existing rows are NOT overwritten, so
    owner verifications made through the API are preserved."""
    business = await session.scalar(
        select(Business).where(Business.business_name == seed_data.BUSINESS["business_name"])
    )
    if business is None:
        business = Business(**seed_data.BUSINESS)
        session.add(business)
        await session.flush()
    for data in seed_data.BRANCHES:
        exists = await session.scalar(
            select(Branch).where(Branch.business_id == business.id, Branch.branch_name == data["branch_name"])
        )
        if exists is None:
            session.add(Branch(business_id=business.id, **data))
    for record in seed_data.service_records():
        exists = await session.scalar(select(ProductService).where(ProductService.slug == record["slug"]))
        if exists is None:
            session.add(ProductService(business_id=business.id, **record))
    await session.commit()
    logger.info("seed_business_done")
    return business


async def seed_knowledge(session: AsyncSession, embedder: EmbeddingProvider) -> int:
    service = KnowledgeIngestionService(session, embedder)
    chunks = 0
    for doc in seed_data.knowledge_documents():
        _, n = await service.upsert_document(**doc)
        chunks += n
    await session.commit()
    logger.info("seed_knowledge_done", extra={"chunks_written": chunks})
    return chunks
