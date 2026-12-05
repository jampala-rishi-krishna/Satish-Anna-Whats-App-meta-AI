from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import VerificationStatus
from app.models.base import Base, JSONType, TimestampMixin, UUIDPkMixin


class Business(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "businesses"

    business_name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    website: Mapped[str | None] = mapped_column(String(255))
    secondary_website: Mapped[str | None] = mapped_column(String(255))
    contact_email: Mapped[str | None] = mapped_column(String(255))
    business_status: Mapped[str] = mapped_column(String(30), default="ACTIVE")
    verification_status: Mapped[str] = mapped_column(
        String(30), default=VerificationStatus.VERIFIED_OFFICIAL.value
    )


class ProductService(UUIDPkMixin, TimestampMixin, Base):
    """A service/product in the H2H catalogue. Unknown facts are stored as NULL."""

    __tablename__ = "product_services"

    business_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("businesses.id", ondelete="SET NULL"), index=True
    )
    service_name: Mapped[str] = mapped_column(String(255), unique=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    category: Mapped[str] = mapped_column(String(80), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    target_customer: Mapped[str | None] = mapped_column(Text)
    benefits: Mapped[str | None] = mapped_column(Text)
    procedure_info: Mapped[str | None] = mapped_column(Text)
    maintenance_info: Mapped[str | None] = mapped_column(Text)
    availability: Mapped[str | None] = mapped_column(String(255))
    price_min: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    price_max: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    pricing_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    faqs: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    related_services: Mapped[list[str]] = mapped_column(JSONType, default=list)
    branch_availability: Mapped[list[str]] = mapped_column(JSONType, default=list)
    knowledge_source: Mapped[str | None] = mapped_column(String(255))
    verification_status: Mapped[str] = mapped_column(
        String(30), default=VerificationStatus.UNCONFIRMED.value
    )
    active: Mapped[bool] = mapped_column(Boolean, default=True)
