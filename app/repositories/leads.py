from __future__ import annotations

import uuid

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Lead


class LeadRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, lead_id: uuid.UUID) -> Lead | None:
        return await self.session.get(Lead, lead_id)

    async def get_by_conversation(self, conversation_id: uuid.UUID) -> Lead | None:
        return await self.session.scalar(select(Lead).where(Lead.conversation_id == conversation_id))

    def list_query(
        self,
        *,
        status: str | None = None,
        assigned_to: uuid.UUID | None = None,
        min_score: int | None = None,
        customer_id: uuid.UUID | None = None,
    ) -> Select[tuple[Lead]]:
        stmt = select(Lead).order_by(Lead.updated_at.desc())
        if status:
            stmt = stmt.where(Lead.lead_status == status)
        if assigned_to:
            stmt = stmt.where(Lead.assigned_to == assigned_to)
        if min_score is not None:
            stmt = stmt.where(Lead.lead_score >= min_score)
        if customer_id:
            stmt = stmt.where(Lead.customer_id == customer_id)
        return stmt
