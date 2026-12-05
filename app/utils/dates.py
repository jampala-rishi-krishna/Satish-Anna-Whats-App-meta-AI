"""UTC time helpers. All persisted timestamps are timezone-aware UTC."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_utc(value: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; treat naive values as UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def from_unix(ts: str | int | float | None) -> datetime | None:
    if ts in (None, ""):
        return None
    try:
        return datetime.fromtimestamp(int(float(ts)), UTC)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def service_window_end(last_customer_message_at: datetime, hours: int = 24) -> datetime:
    start = ensure_utc(last_customer_message_at)
    assert start is not None
    return start + timedelta(hours=hours)


def is_within_window(expires_at: datetime | None, now: datetime | None = None) -> bool:
    expires = ensure_utc(expires_at)
    return expires is not None and (now or utcnow()) < expires
