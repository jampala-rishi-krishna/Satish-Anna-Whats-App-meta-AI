from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import ConsentStatus
from app.models.base import Base, TimestampMixin, UUIDPkMixin


class Customer(UUIDPkMixin, TimestampMixin, Base):
    """A WhatsApp contact. Only data needed for support/lead follow-up is stored."""

    __tablename__ = "customers"

    whatsapp_id: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    phone_number: Mapped[str | None] = mapped_column(String(32))
    customer_name: Mapped[str | None] = mapped_column(String(255))
    preferred_language: Mapped[str | None] = mapped_column(String(10))
    email: Mapped[str | None] = mapped_column(String(255))
    consent_status: Mapped[str] = mapped_column(
        String(20), default=ConsentStatus.UNKNOWN.value, index=True
    )
    consent_source: Mapped[str | None] = mapped_column(String(100))
    consent_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    opt_out_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def is_opted_out(self) -> bool:
        return self.consent_status == ConsentStatus.OPTED_OUT.value
