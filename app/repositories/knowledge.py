from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import Select, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import KnowledgeChunk, KnowledgeDocument


class KnowledgeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, document_id: uuid.UUID) -> KnowledgeDocument | None:
        return await self.session.get(KnowledgeDocument, document_id)

    async def get_by_title(self, title: str) -> KnowledgeDocument | None:
        return await self.session.scalar(
            select(KnowledgeDocument).where(KnowledgeDocument.title == title)
        )

    def list_query(
        self, *, category: str | None = None, active: bool | None = None
    ) -> Select[tuple[KnowledgeDocument]]:
        stmt = select(KnowledgeDocument).order_by(KnowledgeDocument.category, KnowledgeDocument.title)
        if category:
            stmt = stmt.where(KnowledgeDocument.category == category)
        if active is not None:
            stmt = stmt.where(KnowledgeDocument.active == active)
        return stmt

    async def documents(self, ids: Sequence[uuid.UUID] | None = None) -> list[KnowledgeDocument]:
        stmt = select(KnowledgeDocument).where(KnowledgeDocument.active.is_(True))
        if ids:
            stmt = stmt.where(KnowledgeDocument.id.in_(list(ids)))
        return list((await self.session.execute(stmt)).scalars().all())

    async def replace_chunks(self, document_id: uuid.UUID, chunks: list[KnowledgeChunk]) -> None:
        await self.session.execute(
            delete(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id)
        )
        self.session.add_all(chunks)

    def active_chunks_query(
        self, verified_statuses: Sequence[str] | None = None
    ) -> Select[tuple[KnowledgeChunk, KnowledgeDocument]]:
        stmt = (
            select(KnowledgeChunk, KnowledgeDocument)
            .join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.id)
            .where(KnowledgeDocument.active.is_(True))
        )
        if verified_statuses:
            stmt = stmt.where(KnowledgeDocument.verification_status.in_(list(verified_statuses)))
        return stmt
