from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.core.constants import LeadStatus
from app.schemas.common import ORMModel


class LeadRead(ORMModel):
    id: uuid.UUID
    customer_id: uuid.UUID
    conversation_id: uuid.UUID | None
    service_interest: str | None
    preferred_branch_id: uuid.UUID | None
    purchase_intent: str | None
    lead_score: int | None
    lead_status: str
    budget: str | None
    notes: str | None
    assigned_to: uuid.UUID | None
    source: str
    created_at: datetime
    updated_at: datetime


class LeadCreate(BaseModel):
    customer_id: uuid.UUID
    conversation_id: uuid.UUID | None = None
    service_interest: str | None = Field(default=None, max_length=255)
    preferred_branch_id: uuid.UUID | None = None
    purchase_intent: str | None = Field(default=None, pattern="^(LOW|MEDIUM|HIGH)$")
    lead_score: int | None = Field(default=None, ge=0, le=100)
    budget: str | None = Field(default=None, max_length=120, description="Only as stated by customer")
    notes: str | None = Field(default=None, max_length=5000)


class LeadUpdate(BaseModel):
    service_interest: str | None = Field(default=None, max_length=255)
    preferred_branch_id: uuid.UUID | None = None
    purchase_intent: str | None = Field(default=None, pattern="^(LOW|MEDIUM|HIGH)$")
    lead_score: int | None = Field(default=None, ge=0, le=100)
    lead_status: LeadStatus | None = None
    budget: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=5000)


class LeadAssign(BaseModel):
    staff_id: uuid.UUID
