from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Boolean, Float, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import VerificationStatus
from app.models.base import Base, JSONType, TimestampMixin, UUIDPkMixin


class Branch(UUIDPkMixin, TimestampMixin, Base):
    """A physical H2H location. Every customer-facing fact carries a verification status."""

    __tablename__ = "branches"
    __table_args__ = (UniqueConstraint("business_id", "branch_name", name="uq_branch_name"),)

    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    branch_name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(120))
    state: Mapped[str | None] = mapped_column(String(120))
    postal_code: Mapped[str | None] = mapped_column(String(20))
    country: Mapped[str] = mapped_column(String(80), default="India")
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    phone_number: Mapped[str | None] = mapped_column(String(120))
    opening_hours: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    hours_verification_status: Mapped[str] = mapped_column(
        String(30), default=VerificationStatus.UNCONFIRMED.value
    )
    phone_verification_status: Mapped[str] = mapped_column(
        String(30), default=VerificationStatus.UNCONFIRMED.value
    )
    address_verification_status: Mapped[str] = mapped_column(
        String(30), default=VerificationStatus.UNCONFIRMED.value
    )
    verification_notes: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
