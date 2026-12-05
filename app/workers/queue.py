"""Job queue abstraction for webhook processing.

The `webhook_events` table is the durable source of truth: every event is committed there
*before* it is enqueued. The queue only provides low-latency hand-off.

* InlineQueue - processes in the API process with asyncio tasks (development / single box).
* RedisQueue  - LPUSH event ids to a Redis list; the worker process BRPOPs them.

If Redis is unavailable, enqueue logs a warning and returns; the worker's periodic sweep
(`WebhookRepository.recoverable_ids`) picks the event up from the database. Health checks
and webhook verification never depend on Redis.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from app.core import metrics
from app.core.logging import get_logger

logger = get_logger(__name__)
QUEUE_KEY = "h2h:webhook_events"
Processor = Callable[[uuid.UUID], Awaitable[None]]


class JobQueue(Protocol):
    name: str

    async def enqueue(self, event_id: uuid.UUID) -> None: ...
    async def drain(self) -> None: ...


class InlineQueue:
    name = "inline"

    def __init__(self, processor: Processor) -> None:
        self.processor = processor
        self._tasks: set[asyncio.Task[None]] = set()

    async def enqueue(self, event_id: uuid.UUID) -> None:
        task = asyncio.create_task(self._run(event_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, event_id: uuid.UUID) -> None:
        try:
            await self.processor(event_id)
        except Exception:
            # The processor records failures itself; this guards against crashes in the guard.
            logger.exception("inline_job_crashed", extra={"event_id": str(event_id)})

    async def drain(self) -> None:
        """Wait for in-flight jobs (tests and graceful shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)


class RedisQueue:
    name = "redis"

    def __init__(self, redis: Any) -> None:
        self.redis = redis

    async def enqueue(self, event_id: uuid.UUID) -> None:
        try:
            await self.redis.lpush(QUEUE_KEY, str(event_id))
            metrics.inc("queue_enqueued")
        except Exception as exc:
            metrics.inc("queue_enqueue_failed")
            logger.warning("redis_enqueue_failed_db_sweep_will_recover",
                           extra={"event_id": str(event_id), "error": type(exc).__name__})

    async def pop(self, timeout_seconds: float) -> uuid.UUID | None:
        item = await self.redis.brpop(QUEUE_KEY, timeout=max(1, int(timeout_seconds)))
        if not item:
            return None
        raw = item[1].decode() if isinstance(item[1], bytes) else str(item[1])
        try:
            return uuid.UUID(raw)
        except ValueError:
            logger.warning("queue_invalid_item")
            return None

    async def drain(self) -> None:
        return None


async def connect_redis(url: str | None) -> Any | None:
    if not url:
        return None
    try:
        from redis import asyncio as aioredis

        client = aioredis.from_url(url, socket_connect_timeout=2, socket_timeout=5)
        await client.ping()
        return client
    except Exception as exc:
        logger.warning("redis_unavailable", extra={"error": type(exc).__name__})
        return None
