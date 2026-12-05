"""Webhook event processor and the standalone worker process.

Run the worker:  python -m app.workers.webhook_worker
It consumes Redis (when QUEUE_BACKEND=redis), sweeps the DB for unprocessed / failed events
(bounded retries -> DEAD letter), runs the campaign sender, and shuts down gracefully on
SIGINT/SIGTERM.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal
import time
import uuid

from sqlalchemy import func, select

from app.core import metrics
from app.core.config import get_settings
from app.core.constants import WebhookEventType as ET
from app.core.constants import WebhookProcessingStatus as WS
from app.core.logging import configure_logging, correlation_id_ctx, get_logger, safe_exception_summary
from app.database.session import dispose_engine, get_session_factory
from app.models import WebhookEvent
from app.repositories.webhooks import WebhookRepository
from app.services.ai.settings_store import load_runtime_settings
from app.services.container import ServiceContainer
from app.services.conversations.manager import ConversationManager
from app.workers.queue import RedisQueue, connect_redis

logger = get_logger(__name__)


class WebhookProcessor:
    def __init__(self, container: ServiceContainer) -> None:
        self.container = container

    async def process(self, event_id: uuid.UUID) -> None:
        settings = self.container.settings
        token = correlation_id_ctx.set(f"evt-{str(event_id)[:8]}")
        start = time.perf_counter()
        try:
            async with self.container.session_factory() as session:
                repo = WebhookRepository(session)
                if not await repo.claim(event_id, settings.webhook_max_retries):
                    return  # already processed / being processed by another worker / out of retries
                event = await repo.get(event_id)
                assert event is not None
                try:
                    status = await self._dispatch(session, event.event_type, event.payload, event.id)
                except Exception as exc:
                    await session.rollback()
                    event = await repo.get(event_id)
                    assert event is not None
                    exhausted = event.retry_count + 1 >= settings.webhook_max_retries
                    await repo.mark(event_id, WS.DEAD if exhausted else WS.FAILED,
                                    error=safe_exception_summary(exc), bump_retry=True)
                    metrics.inc("webhook_events_processed", {"status": "dead" if exhausted else "failed"})
                    logger.exception("webhook_event_failed", extra={"event_id": str(event_id), "dead": exhausted})
                    return
                await repo.mark(event_id, status)
                metrics.inc("webhook_events_processed", {"status": status.value.lower(), "type": event.event_type})
        finally:
            metrics.observe_ms("webhook_processing", (time.perf_counter() - start) * 1000)
            correlation_id_ctx.reset(token)

    async def _dispatch(self, session, event_type: str, payload: dict, event_id: uuid.UUID) -> WS:  # type: ignore[no-untyped-def]
        settings = self.container.settings
        if event_type == ET.MESSAGE.value:
            result = await self.container.orchestrator(session).handle_message_event(payload, event_id)
            logger.info("message_event_processed", extra={"action": result.action})
            return WS.PROCESSED
        if event_type == ET.STATUS.value:
            await ConversationManager(session, settings).apply_status(payload)
            return WS.PROCESSED
        if event_type == ET.MESSAGE_ECHO.value:
            rs = await load_runtime_settings(session, settings)
            await ConversationManager(session, settings).record_echo(payload, event_id,
                                                                     rs.takeover_on_business_app_reply)
            return WS.PROCESSED
        # account_update, template status, history, app-state sync, errors: stored for audit.
        return WS.IGNORED


async def report_unprocessed(container: ServiceContainer) -> dict[str, int]:
    """Count DEAD / FAILED events so nothing is lost silently (logged + metric each time)."""
    async with container.session_factory() as session:
        rows = (await session.execute(
            select(WebhookEvent.processing_status, func.count())
            .where(WebhookEvent.processing_status.in_([WS.DEAD.value, WS.FAILED.value]))
            .group_by(WebhookEvent.processing_status)
        )).all()
    counts = {status: int(n) for status, n in rows}
    if counts:
        for status, n in counts.items():
            metrics.inc("webhook_events_unprocessed_seen", {"status": status.lower()}, value=n)
        logger.warning("webhook_events_need_attention", extra={
            "dead": counts.get(WS.DEAD.value, 0), "failed": counts.get(WS.FAILED.value, 0),
            "hint": "inspect GET /api/v1/admin/webhooks?status=DEAD and retry with POST .../retry"})
    return counts


async def sweep_once(container: ServiceContainer, processor: WebhookProcessor) -> int:
    settings = container.settings
    async with container.session_factory() as session:
        repo = WebhookRepository(session)
        ids = await repo.recoverable_ids(settings.worker_stale_event_seconds, settings.webhook_max_retries)
        for event_id in ids:
            event = await repo.get(event_id)
            if event and event.processing_status == WS.PROCESSING.value:
                await repo.reset_stuck(event_id)
    for event_id in ids:
        await processor.process(event_id)
    return len(ids)


async def run_worker() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.validate_runtime()
    redis = await connect_redis(settings.redis_url) if settings.queue_backend == "redis" else None
    container = ServiceContainer.build(settings, get_session_factory(), redis)
    processor = WebhookProcessor(container)
    queue = RedisQueue(redis) if redis is not None else None

    from app.workers.campaign_worker import CampaignSender

    campaigns = CampaignSender(container)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, AttributeError, ValueError):
            loop.add_signal_handler(sig, stop.set)

    logger.info("worker_started", extra={"queue": queue.name if queue else "db-sweep-only",
                                         "campaigns_enabled": settings.campaigns_enabled})
    last_sweep = 0.0
    last_report = time.monotonic()
    await report_unprocessed(container)
    while not stop.is_set():
        try:
            if queue is not None:
                event_id = await queue.pop(settings.worker_poll_interval_seconds)
                if event_id is not None:
                    await processor.process(event_id)
            else:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=settings.worker_poll_interval_seconds)
            if time.monotonic() - last_sweep >= settings.worker_poll_interval_seconds:
                await sweep_once(container, processor)
                if settings.campaigns_enabled:
                    await campaigns.tick(stop)
                last_sweep = time.monotonic()
            if time.monotonic() - last_report >= 300:
                await report_unprocessed(container)
                last_report = time.monotonic()
        except asyncio.CancelledError:
            break
        except Exception:
            metrics.inc("worker_loop_errors")
            logger.exception("worker_loop_error")
            await asyncio.sleep(min(settings.worker_poll_interval_seconds, 5))
    logger.info("worker_stopping")
    await container.aclose()
    await dispose_engine()


def main() -> None:
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run_worker())


if __name__ == "__main__":
    main()
