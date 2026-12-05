from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.schemas.common import ORMModel


class CustomerRead(ORMModel):
    id: uuid.UUID
    whatsapp_id: str
    phone_number: str | None
    customer_name: str | None
    preferred_language: str | None
    email: str | None
    consent_status: str
    consent_source: str | None
    consent_timestamp: datetime | None
    opt_out_timestamp: datetime | None
    created_at: datetime
    updated_at: datetime


class CustomerUpdate(BaseModel):
    customer_name: str | None = Field(default=None, max_length=255)
    preferred_language: str | None = Field(default=None, pattern=r"^[a-z]{2}(-[A-Za-z]{2,4})?$")
    email: EmailStr | None = None


class ConsentChange(BaseModel):
    source: str = Field(default="staff_api", max_length=100)
    note: str | None = Field(default=None, max_length=500)
