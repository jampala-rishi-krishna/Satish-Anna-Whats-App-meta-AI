from __future__ import annotations

import uuid

from sqlalchemy import Select, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import AutomationMode, ConversationStatus
from app.models import Conversation, HumanTakeoverLog
from app.models.base import utcnow
from app.utils.idempotency import insert_ignore_conflict


class ConversationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, conversation_id: uuid.UUID) -> Conversation | None:
        return await self.session.get(Conversation, conversation_id)

    async def get_for_update(self, conversation_id: uuid.UUID) -> Conversation | None:
        """Row-locks the conversation (SELECT ... FOR UPDATE on PostgreSQL)."""
        return await self.session.scalar(
            select(Conversation)
            .where(Conversation.id == conversation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def get_open_for_customer(self, customer_id: uuid.UUID) -> Conversation | None:
        return await self.session.scalar(
            select(Conversation).where(
                Conversation.customer_id == customer_id,
                Conversation.status == ConversationStatus.OPEN.value,
            )
        )

    async def get_or_create_open(
        self, customer_id: uuid.UUID, phone_number_id: str | None
    ) -> tuple[Conversation, bool]:
        existing = await self.get_open_for_customer(customer_id)
        if existing:
            return existing, False
        now = utcnow()
        # ON CONFLICT against the partial unique index: a concurrent worker that created the
        # open conversation first wins, and we reuse theirs.
        created = await insert_ignore_conflict(
            self.session,
            Conversation.__table__,  # type: ignore[arg-type]
            {
                "id": uuid.uuid4(),
                "customer_id": customer_id,
                "whatsapp_phone_number_id": phone_number_id,
                "status": ConversationStatus.OPEN.value,
                "automation_mode": AutomationMode.AI_ACTIVE.value,
                "needs_attention": False,
                "created_at": now,
                "updated_at": now,
            },
            ["customer_id"],
            index_where=text("status = 'OPEN'"),
        )
        conversation = await self.get_open_for_customer(customer_id)
        assert conversation is not None
        return conversation, created

    def list_query(
        self,
        *,
        mode: str | None = None,
        status: str | None = None,
        customer_id: uuid.UUID | None = None,
        needs_attention: bool | None = None,
    ) -> Select[tuple[Conversation]]:
        stmt = select(Conversation).order_by(
            Conversation.last_message_at.desc().nulls_last(), Conversation.created_at.desc()
        )
        if mode:
            stmt = stmt.where(Conversation.automation_mode == mode)
        if status:
            stmt = stmt.where(Conversation.status == status)
        if customer_id:
            stmt = stmt.where(Conversation.customer_id == customer_id)
        if needs_attention is not None:
            stmt = stmt.where(Conversation.needs_attention == needs_attention)
        return stmt

    def takeover_history_query(self, conversation_id: uuid.UUID) -> Select[tuple[HumanTakeoverLog]]:
        return (
            select(HumanTakeoverLog)
            .where(HumanTakeoverLog.conversation_id == conversation_id)
            .order_by(HumanTakeoverLog.created_at.desc())
        )
