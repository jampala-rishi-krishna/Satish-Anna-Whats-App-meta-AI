from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, JSONType, UUIDPkMixin


class NotificationType(StrEnum):
    HUMAN_REQUESTED = "HUMAN_REQUESTED"
    AUTO_ESCALATED = "AUTO_ESCALATED"
    CUSTOMER_MESSAGE_WHILE_HUMAN_ACTIVE = "CUSTOMER_MESSAGE_WHILE_HUMAN_ACTIVE"
    BUSINESS_APP_TAKEOVER = "BUSINESS_APP_TAKEOVER"
    DELIVERY_FAILED = "DELIVERY_FAILED"
    MEDICAL_SUITABILITY = "MEDICAL_SUITABILITY"


class StaffNotification(UUIDPkMixin, CreatedAtMixin, Base):
    """Something staff should look at. Payload holds masked/minimal data only (no secrets)."""

    __tablename__ = "staff_notifications"
    __table_args__ = (
        # At most one UNREAD notification per conversation and type (dedupes alert storms).
        Index(
            "uq_staff_notifications_unread",
            "conversation_id",
            "type",
            unique=True,
            postgresql_where=text("read_at IS NULL"),
            sqlite_where=text("read_at IS NULL"),
        ),
    )

    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(50), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    read_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
