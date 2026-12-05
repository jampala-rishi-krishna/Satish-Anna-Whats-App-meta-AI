"""Bounded exponential backoff with full jitter, rate-limit header parsing and a
loop-safe concurrency limiter shared by the provider clients."""

from __future__ import annotations

import asyncio
import random
import re
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from email.utils import parsedate_to_datetime


def backoff_delay(attempt: int, base: float = 0.5, cap: float = 8.0, retry_after: float | None = None) -> float:
    """Delay before retry number `attempt` (0-based). Honours Retry-After when sensible."""
    if retry_after is not None and 0 <= retry_after <= cap * 2:
        return retry_after
    return random.uniform(0, min(cap, base * (2**attempt)))


def parse_retry_after(value: str | None) -> float | None:
    """Retry-After as seconds. Accepts delta-seconds or an HTTP-date (RFC 9110)."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    return max(0.0, when.timestamp() - time.time())


_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")


def parse_duration(value: str | None) -> float | None:
    """Parse rate-limit reset durations: '7.66s', '2m59.56s', '120ms', '1h2m', or bare seconds.

    A bare number larger than ~10 years of seconds is treated as an epoch timestamp.
    """
    if not value:
        return None
    value = value.strip().lower()
    try:
        number = float(value)
    except ValueError:
        parts = _DURATION_PART.findall(value)
        if not parts or "".join(n + u for n, u in parts) != value.replace(" ", ""):
            return None
        scale = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
        return sum(float(n) * scale[u] for n, u in parts)
    if number > 315_360_000:  # epoch seconds
        return max(0.0, number - time.time())
    return max(0.0, number)


RATE_LIMIT_RESET_HEADERS = (
    "x-ratelimit-reset-requests",
    "x-ratelimit-reset-tokens",
    "x-ratelimit-reset",
    "ratelimit-reset",
)


def rate_limit_wait(headers: Mapping[str, str]) -> float | None:
    """Seconds the provider asks us to wait (Retry-After first, then reset headers)."""
    lowered = {k.lower(): v for k, v in headers.items()}
    retry_after = parse_retry_after(lowered.get("retry-after"))
    if retry_after is not None:
        return retry_after
    waits = [w for h in RATE_LIMIT_RESET_HEADERS if (w := parse_duration(lowered.get(h))) is not None]
    return max(waits) if waits else None


class QueueTimeout(Exception):
    """A request waited longer than the configured queue timeout for a concurrency slot."""


class ConcurrencyLimiter:
    """Bounded concurrency with a bounded wait ("queue") for a slot.

    Semaphores are created lazily per running event loop, so one client instance can be
    used safely from several loops (tests, worker restarts).
    """

    def __init__(self, max_concurrency: int, queue_timeout_seconds: float | None = None) -> None:
        self.max_concurrency = max(1, max_concurrency)
        self.queue_timeout_seconds = queue_timeout_seconds
        self._semaphores: dict[int, asyncio.Semaphore] = {}
        self.waiting = 0

    def _semaphore(self) -> asyncio.Semaphore:
        loop_id = id(asyncio.get_running_loop())
        sem = self._semaphores.get(loop_id)
        if sem is None:
            if len(self._semaphores) > 16:  # drop semaphores of loops that are long gone
                self._semaphores.clear()
            sem = self._semaphores[loop_id] = asyncio.Semaphore(self.max_concurrency)
        return sem

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[float]:
        """Yields seconds spent waiting for the slot; raises QueueTimeout if too long."""
        sem = self._semaphore()
        start = time.perf_counter()
        self.waiting += 1
        try:
            if self.queue_timeout_seconds is not None and self.queue_timeout_seconds > 0:
                try:
                    await asyncio.wait_for(sem.acquire(), timeout=self.queue_timeout_seconds)
                except TimeoutError as exc:
                    raise QueueTimeout from exc
            else:
                await sem.acquire()
        finally:
            self.waiting -= 1
        try:
            yield time.perf_counter() - start
        finally:
            sem.release()
