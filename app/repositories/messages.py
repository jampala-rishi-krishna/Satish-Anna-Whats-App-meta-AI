from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import DELIVERY_STATUS_RANK, DeliveryStatus
from app.models import Message
from app.models.base import utcnow
from app.utils.idempotency import insert_ignore_conflict


class MessageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, message_id: uuid.UUID) -> Message | None:
        return await self.session.get(Message, message_id)

    async def get_by_meta_id(self, meta_message_id: str) -> Message | None:
        return await self.session.scalar(
            select(Message).where(Message.meta_message_id == meta_message_id)
        )

    async def get_by_idempotency_key(self, key: str) -> Message | None:
        return await self.session.scalar(select(Message).where(Message.idempotency_key == key))

    async def insert_if_absent(self, values: dict[str, Any]) -> tuple[Message, bool]:
        """Insert a message keyed by meta_message_id. Returns (message, created)."""
        values = {"id": uuid.uuid4(), "created_at": utcnow(), **values}
        created = await insert_ignore_conflict(
            self.session,
            Message.__table__,  # type: ignore[arg-type]
            values,
            ["meta_message_id"],
        )
        message = await self.get_by_meta_id(values["meta_message_id"])
        assert message is not None
        return message, created

    async def reserve_outbound(self, values: dict[str, Any]) -> tuple[Message, bool]:
        """Reserve an outbound send slot keyed by idempotency_key.

        Returns (message, created). If created is False the send was already attempted
        and must not be repeated.
        """
        values = {"id": uuid.uuid4(), "created_at": utcnow(), **values}
        created = await insert_ignore_conflict(
            self.session,
            Message.__table__,  # type: ignore[arg-type]
            values,
            ["idempotency_key"],
        )
        message = await self.get_by_idempotency_key(values["idempotency_key"])
        assert message is not None
        return message, created

    async def recent_history(self, conversation_id: uuid.UUID, limit: int) -> list[Message]:
        rows = (
            await self.session.execute(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at.desc())
                .limit(limit)
            )
        ).scalars().all()
        return list(reversed(rows))

    def list_for_conversation(self, conversation_id: uuid.UUID) -> Select[tuple[Message]]:
        return (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.asc())
        )

    async def apply_status(
        self, meta_message_id: str, status: str, at: datetime | None, error: str | None
    ) -> Message | None:
        """Apply a delivery status; never downgrades (read -> delivered arrives out of order)."""
        message = await self.get_by_meta_id(meta_message_id)
        if message is None:
            return None
        try:
            new = DeliveryStatus(status.upper())
        except ValueError:
            return message
        when = at or utcnow()
        if new == DeliveryStatus.FAILED:
            message.delivery_status = new.value
            message.error = (error or "failed")[:1000]
            return message
        current_rank = DELIVERY_STATUS_RANK.get(DeliveryStatus(message.delivery_status), -1) \
            if message.delivery_status in DeliveryStatus.__members__ else -1
        if DELIVERY_STATUS_RANK.get(new, -1) > current_rank:
            message.delivery_status = new.value
        if new == DeliveryStatus.SENT and not message.sent_at:
            message.sent_at = when
        if new == DeliveryStatus.DELIVERED and not message.delivered_at:
            message.delivered_at = when
        if new in (DeliveryStatus.READ, DeliveryStatus.PLAYED):
            message.read_at = message.read_at or when
            message.delivered_at = message.delivered_at or when
        return message
