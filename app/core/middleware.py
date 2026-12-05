"""ASGI middleware: request IDs, security headers, body-size limits and rate limiting."""

from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import metrics
from app.core.logging import correlation_id_ctx, get_logger, request_id_ctx

logger = get_logger("app.http")

_SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
]


async def _send_json(send: Send, status: int, body: bytes, extra: list[tuple[bytes, bytes]]) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), *extra],
        }
    )
    await send({"type": "http.response.body", "body": body})


class RequestContextMiddleware:
    """Assigns request/correlation IDs, adds security headers and logs each request."""

    def __init__(self, app: ASGIApp, *, hsts: bool = False) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        incoming = headers.get(b"x-request-id", b"").decode("latin-1")[:64]
        request_id = incoming if incoming.replace("-", "").isalnum() else uuid.uuid4().hex
        correlation = headers.get(b"x-correlation-id", b"").decode("latin-1")[:64] or request_id
        rid_token = request_id_ctx.set(request_id)
        cid_token = correlation_id_ctx.set(correlation)
        start = time.perf_counter()
        status_holder = {"status": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                extra = [(b"x-request-id", request_id.encode())]
                extra.extend(_SECURITY_HEADERS)
                if self.hsts:
                    extra.append((b"strict-transport-security", b"max-age=31536000"))
                message["headers"] = list(message.get("headers", [])) + extra
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = (time.perf_counter() - start) * 1000
            path = scope.get("path", "")
            metrics.inc("http_requests", {"status": str(status_holder["status"])})
            if not path.startswith("/health"):
                logger.info(
                    "http_request",
                    extra={
                        "method": scope.get("method"),
                        "path": path,
                        "status": status_holder["status"],
                        "duration_ms": round(elapsed, 2),
                    },
                )
            request_id_ctx.reset(rid_token)
            correlation_id_ctx.reset(cid_token)


class BodySizeLimitMiddleware:
    """Rejects bodies larger than `max_bytes` (checks Content-Length and streamed size)."""

    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        if declared and declared.isdigit() and int(declared) > self.max_bytes:
            await _send_json(send, 413, b'{"error":{"code":"payload_too_large"}}', [])
            return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _BodyTooLarge
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _BodyTooLarge:
            await _send_json(send, 413, b'{"error":{"code":"payload_too_large"}}', [])


class _BodyTooLarge(Exception):
    pass


class RateLimiter:
    """Fixed-window limiter. Uses Redis when available, otherwise in-memory (per process).

    Redis failures degrade to the in-memory limiter rather than blocking traffic.
    """

    def __init__(self, redis: Any | None = None) -> None:
        self.redis = redis
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    async def hit(self, key: str, limit: int, window_seconds: int = 60) -> bool:
        if limit <= 0:
            return True
        if self.redis is not None:
            try:
                bucket = f"rl:{key}:{int(time.time() // window_seconds)}"
                count = await self.redis.incr(bucket)
                if count == 1:
                    await self.redis.expire(bucket, window_seconds)
                return int(count) <= limit
            except Exception:
                logger.warning("rate_limiter_redis_unavailable")
        now = time.monotonic()
        hits = self._hits[key]
        while hits and now - hits[0] > window_seconds:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        return True


class RateLimitMiddleware:
    """Per-client-IP rate limit for API and webhook routes (health checks are exempt)."""

    def __init__(
        self, app: ASGIApp, *, limiter: RateLimiter, per_minute: int, login_per_minute: int
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.per_minute = per_minute
        self.login_per_minute = login_per_minute

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        if path.startswith("/health") or path == "/metrics":
            await self.app(scope, receive, send)
            return
        client_ip = _client_ip(scope)
        is_login = path.endswith("/auth/login")
        limit = self.login_per_minute if is_login else self.per_minute
        bucket = f"{'login' if is_login else 'api'}:{client_ip}"
        if not await self.limiter.hit(bucket, limit):
            metrics.inc("rate_limited")
            await _send_json(
                send, 429, b'{"error":{"code":"rate_limited"}}', [(b"retry-after", b"60")]
            )
            return
        await self.app(scope, receive, send)


def _client_ip(scope: Scope) -> str:
    # Behind Caddy the real client is the first X-Forwarded-For entry. Uvicorn's
    # --proxy-headers with --forwarded-allow-ips already rewrites scope["client"].
    client = scope.get("client")
    return client[0] if client else "unknown"
