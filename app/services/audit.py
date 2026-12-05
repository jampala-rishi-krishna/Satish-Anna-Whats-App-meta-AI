"""Audit trail for staff/admin actions (never include secrets in details)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models import AuditLog

logger = get_logger("app.audit")


def record_audit(
    session: AsyncSession,
    *,
    actor_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: str | uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(AuditLog(actor_id=actor_id, action=action, entity_type=entity_type,
                         entity_id=str(entity_id) if entity_id else None, details=details or {}))
    logger.info("audit", extra={"action": action, "entity_type": entity_type,
                                "entity_id": str(entity_id) if entity_id else None,
                                "actor_id": str(actor_id) if actor_id else None})
