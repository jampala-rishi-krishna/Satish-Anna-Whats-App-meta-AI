from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from app.core.constants import VerificationStatus
from app.schemas.common import ORMModel


class BusinessRead(ORMModel):
    id: uuid.UUID
    business_name: str
    description: str | None
    website: str | None
    secondary_website: str | None
    contact_email: str | None
    business_status: str
    verification_status: str
    created_at: datetime
    updated_at: datetime


class BranchRead(ORMModel):
    id: uuid.UUID
    business_id: uuid.UUID
    branch_name: str
    address: str | None
    city: str | None
    state: str | None
    postal_code: str | None
    country: str
    latitude: float | None
    longitude: float | None
    phone_number: str | None
    opening_hours: dict[str, Any] | None
    hours_verification_status: str
    phone_verification_status: str
    address_verification_status: str
    verification_notes: str | None
    active: bool
    created_at: datetime
    updated_at: datetime


class BranchUpdate(BaseModel):
    """Owner/admin corrections. Marking a fact VERIFIED_* lets the AI state it as confirmed."""

    address: str | None = Field(default=None, max_length=1000)
    phone_number: str | None = Field(default=None, max_length=120)
    opening_hours: dict[str, Any] | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    hours_verification_status: VerificationStatus | None = None
    phone_verification_status: VerificationStatus | None = None
    address_verification_status: VerificationStatus | None = None
    verification_notes: str | None = Field(default=None, max_length=2000)
    active: bool | None = None


class ServiceRead(ORMModel):
    id: uuid.UUID
    service_name: str
    slug: str
    category: str
    description: str | None
    target_customer: str | None
    benefits: str | None
    procedure_info: str | None
    maintenance_info: str | None
    availability: str | None
    price_min: Decimal | None
    price_max: Decimal | None
    pricing_verified: bool
    faqs: list[dict[str, Any]]
    related_services: list[str]
    branch_availability: list[str]
    knowledge_source: str | None
    verification_status: str
    active: bool


class ServiceUpdate(BaseModel):
    description: str | None = Field(default=None, max_length=5000)
    target_customer: str | None = Field(default=None, max_length=2000)
    benefits: str | None = Field(default=None, max_length=5000)
    procedure_info: str | None = Field(default=None, max_length=5000)
    maintenance_info: str | None = Field(default=None, max_length=5000)
    availability: str | None = Field(default=None, max_length=255)
    price_min: Decimal | None = Field(default=None, ge=0)
    price_max: Decimal | None = Field(default=None, ge=0)
    pricing_verified: bool | None = None
    verification_status: VerificationStatus | None = None
    active: bool | None = None


class KnowledgeDocumentRead(ORMModel):
    id: uuid.UUID
    title: str
    content: str
    category: str
    source: str | None
    verification_status: str
    active: bool
    created_at: datetime
    updated_at: datetime


class KnowledgeDocumentCreate(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    content: str = Field(min_length=10, max_length=100_000)
    category: str = Field(min_length=2, max_length=80)
    source: str | None = Field(default=None, max_length=500)
    verification_status: VerificationStatus = VerificationStatus.UNCONFIRMED
    ingest: bool = True


class KnowledgeIngestRequest(BaseModel):
    document_ids: list[uuid.UUID] | None = Field(
        default=None, description="Re-chunk and re-embed these documents; all active if omitted"
    )


class KnowledgeIngestResponse(BaseModel):
    documents: int
    chunks: int
    embedding_provider: str


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    verified_only: bool = False


class RetrievedChunk(BaseModel):
    document_id: uuid.UUID
    title: str
    category: str
    content: str
    score: float
    verification_status: str
    source: str | None
