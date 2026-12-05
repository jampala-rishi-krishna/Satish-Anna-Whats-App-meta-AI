from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import Select, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import WebhookProcessingStatus as WS
from app.models import WebhookEvent
from app.models.base import utcnow
from app.utils.idempotency import insert_ignore_conflict


class WebhookRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, event_id: uuid.UUID) -> WebhookEvent | None:
        return await self.session.get(WebhookEvent, event_id)

    async def insert_if_new(self, values: dict[str, Any]) -> uuid.UUID | None:
        """Persist an event. Returns its id, or None if this dedup key was already stored."""
        event_id = uuid.uuid4()
        inserted = await insert_ignore_conflict(
            self.session,
            WebhookEvent.__table__,  # type: ignore[arg-type]
            {
                "id": event_id,
                "processing_status": WS.RECEIVED.value,
                "retry_count": 0,
                "received_at": utcnow(),
                **values,
            },
            ["deduplication_key"],
        )
        return event_id if inserted else None

    async def claim(self, event_id: uuid.UUID, max_retries: int) -> bool:
        """Atomically move an event to PROCESSING. Only one worker can win the claim."""
        result = await self.session.execute(
            update(WebhookEvent)
            .where(
                WebhookEvent.id == event_id,
                or_(
                    WebhookEvent.processing_status == WS.RECEIVED.value,
                    (WebhookEvent.processing_status == WS.FAILED.value)
                    & (WebhookEvent.retry_count < max_retries),
                ),
            )
            .values(processing_status=WS.PROCESSING.value, processing_started_at=utcnow())
        )
        await self.session.commit()
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def mark(
        self, event_id: uuid.UUID, status: WS, *, error: str | None = None, bump_retry: bool = False
    ) -> None:
        event = await self.get(event_id)
        if event is None:
            return
        event.processing_status = status.value
        event.error = error[:2000] if error else None
        if bump_retry:
            event.retry_count += 1
        if status in (WS.PROCESSED, WS.IGNORED, WS.DEAD):
            event.processed_at = utcnow()
        await self.session.commit()

    async def recoverable_ids(self, stale_seconds: int, max_retries: int, limit: int = 50) -> list[uuid.UUID]:
        """Events that need (re)processing: never picked up, failed-with-budget, or stuck."""
        now = utcnow()
        cutoff = now - timedelta(seconds=stale_seconds)
        stuck_cutoff = now - timedelta(minutes=10)
        stmt = (
            select(WebhookEvent.id)
            .where(
                or_(
                    (WebhookEvent.processing_status == WS.RECEIVED.value)
                    & (WebhookEvent.received_at < cutoff),
                    (WebhookEvent.processing_status == WS.FAILED.value)
                    & (WebhookEvent.retry_count < max_retries),
                    (WebhookEvent.processing_status == WS.PROCESSING.value)
                    & (WebhookEvent.processing_started_at < stuck_cutoff),
                )
            )
            .order_by(WebhookEvent.received_at)
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def reset_stuck(self, event_id: uuid.UUID) -> None:
        await self.session.execute(
            update(WebhookEvent)
            .where(WebhookEvent.id == event_id, WebhookEvent.processing_status == WS.PROCESSING.value)
            .values(processing_status=WS.FAILED.value, error="stuck_in_processing")
        )
        await self.session.commit()

    def list_query(self, *, status: str | None = None, event_type: str | None = None) -> Select[tuple[WebhookEvent]]:
        stmt = select(WebhookEvent).order_by(WebhookEvent.received_at.desc())
        if status:
            stmt = stmt.where(WebhookEvent.processing_status == status)
        if event_type:
            stmt = stmt.where(WebhookEvent.event_type == event_type)
        return stmt
