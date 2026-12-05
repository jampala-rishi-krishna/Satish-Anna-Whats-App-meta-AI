from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import LeadStatus
from app.models.base import Base, TimestampMixin, UUIDPkMixin


class Lead(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "leads"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    # One lead per conversation (unique) so repeated messages update rather than duplicate.
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), unique=True
    )
    service_interest: Mapped[str | None] = mapped_column(String(255))
    preferred_branch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("branches.id", ondelete="SET NULL")
    )
    purchase_intent: Mapped[str | None] = mapped_column(String(20))  # LOW / MEDIUM / HIGH
    lead_score: Mapped[int | None] = mapped_column(Integer, index=True)
    lead_status: Mapped[str] = mapped_column(String(30), default=LeadStatus.NEW.value, index=True)
    # Only ever set from what the customer explicitly states or staff record. Never inferred.
    budget: Mapped[str | None] = mapped_column(String(120))
    notes: Mapped[str | None] = mapped_column(Text)
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("staff_users.id", ondelete="SET NULL"), index=True
    )
    source: Mapped[str] = mapped_column(String(30), default="WHATSAPP_AI")
