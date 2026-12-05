"""Structured JSON logging with request/correlation IDs and secret redaction."""

from __future__ import annotations

import json
import logging
import re
import sys
import traceback
from contextvars import ContextVar
from datetime import UTC, datetime
from types import TracebackType
from typing import Any

from app.services.privacy.pii import mask_text

request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)
correlation_id_ctx: ContextVar[str | None] = ContextVar("correlation_id", default=None)

_SENSITIVE_KEYS = re.compile(
    r"(authorization|password|passwd|secret|token|api[_-]?key|access[_-]?key|cookie)", re.I
)
_BEARER = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/=]+", re.I)
_LONG_DIGITS = re.compile(r"\b(\d{2})\d{5,}(\d{3})\b")
_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}


def mask_phone(value: str | None) -> str | None:
    """Mask a phone/WhatsApp ID for logs: 918121999243 -> 91*******243."""
    if not value:
        return value
    digits = str(value)
    if len(digits) <= 5:
        return "*" * len(digits)
    return digits[:2] + "*" * (len(digits) - 5) + digits[-3:]


def redact(value: Any, key: str | None = None) -> Any:
    if key and _SENSITIVE_KEYS.search(key):
        return "***REDACTED***"
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return mask_text(_LONG_DIGITS.sub(r"\1*****\2", _BEARER.sub(r"\1***", value)))
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        if rid := request_id_ctx.get():
            payload["request_id"] = rid
        if cid := correlation_id_ctx.get():
            payload["correlation_id"] = cid
        for key, val in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = redact(val, key)
        if record.exc_info and record.exc_info[1] is not None:
            payload.update(safe_exception_fields(record.exc_info[1]))
        return json.dumps(payload, default=str, ensure_ascii=False)


# Exceptions whose messages are written by our own code (no customer text) may be logged in full.
_SAFE_MESSAGE_EXCEPTIONS = {
    "ProviderError", "AppError", "NotFoundError", "ConflictError", "PolicyViolationError", "AuthError",
    "ForbiddenError", "TimeoutError", "ReadTimeout", "ConnectTimeout", "ConnectError", "QueueTimeout",
}


def _frames(tb: TracebackType | None, limit: int = 12) -> list[str]:
    return [f"{f.filename.replace(chr(92), '/').split('/backend/')[-1]}:{f.lineno} in {f.name}"
            for f in traceback.extract_tb(tb)[-limit:]]


def safe_exception_fields(exc: BaseException) -> dict[str, Any]:
    """Diagnostic info without the exception message (which may quote customer text).

    Keeps: exception type, the chain of types, and code locations (file:line in function).
    The message is kept only for our own error types, and is still PII-masked.
    """
    chain: list[str] = []
    cur: BaseException | None = exc
    seen = 0
    while cur is not None and seen < 5:
        chain.append(type(cur).__name__)
        cur, seen = cur.__cause__ or cur.__context__, seen + 1
    fields: dict[str, Any] = {"exc_type": type(exc).__name__, "exc_chain": chain,
                              "exc_frames": _frames(exc.__traceback__)}
    if type(exc).__name__ in _SAFE_MESSAGE_EXCEPTIONS:
        fields["exc_message"] = mask_text(str(exc))[:300]
    return fields


def safe_exception_summary(exc: BaseException) -> str:
    """One-line, content-free summary for DB error columns: 'ValueError at app/x.py:12 in fn'."""
    frames = _frames(exc.__traceback__, limit=1)
    where = f" at {frames[-1]}" if frames else ""
    message = f": {mask_text(str(exc))[:200]}" if type(exc).__name__ in _SAFE_MESSAGE_EXCEPTIONS else ""
    return f"{type(exc).__name__}{where}{message}"


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    # Third-party HTTP clients log full URLs/headers at DEBUG; keep them quiet.
    for noisy in ("httpx", "httpcore", "asyncio", "aiosqlite"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
