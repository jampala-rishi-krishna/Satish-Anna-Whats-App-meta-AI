from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import AutomationMode, ConversationStatus
from app.models.base import Base, TimestampMixin, UUIDPkMixin


class Conversation(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "conversations"
    __table_args__ = (
        # At most one OPEN conversation per customer (protects against concurrent creation).
        Index(
            "uq_conversations_one_open_per_customer",
            "customer_id",
            unique=True,
            postgresql_where=text("status = 'OPEN'"),
            sqlite_where=text("status = 'OPEN'"),
        ),
    )

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    branch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("branches.id", ondelete="SET NULL"), index=True
    )
    whatsapp_phone_number_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default=ConversationStatus.OPEN.value, index=True)
    automation_mode: Mapped[str] = mapped_column(
        String(20), default=AutomationMode.AI_ACTIVE.value, index=True
    )
    assigned_staff_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("staff_users.id", ondelete="SET NULL")
    )
    mode_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Human takeover audit (latest takeover / release). taken_over_by is NULL for system takeovers
    # (auto-escalation, Coexistence echo); the reason is in human_takeover_logs.
    taken_over_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    taken_over_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("staff_users.id", ondelete="SET NULL")
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_customer_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    service_window_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    intent: Mapped[str | None] = mapped_column(String(50))
    lead_score: Mapped[int | None] = mapped_column(Integer)
    needs_attention: Mapped[bool] = mapped_column(default=False)
