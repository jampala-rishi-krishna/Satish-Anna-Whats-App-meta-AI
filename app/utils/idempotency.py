"""Idempotency/deduplication keys and dialect-aware insert-if-absent."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import Table
from sqlalchemy.ext.asyncio import AsyncSession


def fingerprint(payload: Any) -> str:
    """Stable SHA-256 of a JSON-able payload (key order independent)."""
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def reply_key(inbound_message_id: str) -> str:
    return f"reply:{inbound_message_id}"


async def insert_ignore_conflict(
    session: AsyncSession,
    table: Table,
    values: dict[str, Any],
    conflict_columns: list[str],
    index_where: Any | None = None,
) -> bool:
    """INSERT ... ON CONFLICT DO NOTHING on PostgreSQL and SQLite.

    Returns True when a row was inserted, False when it already existed. Safe under
    concurrency: the database's unique constraint is the arbiter.
    """
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    dialect = session.bind.dialect.name if session.bind else "postgresql"
    insert: Any = pg_insert if dialect == "postgresql" else sqlite_insert
    stmt = insert(table).values(**values).on_conflict_do_nothing(
        index_elements=conflict_columns, index_where=index_where
    )
    result = await session.execute(stmt)
    return bool(result.rowcount)  # type: ignore[attr-defined]
