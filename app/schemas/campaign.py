from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core.constants import TemplateCategory
from app.schemas.common import ORMModel


class CampaignCreate(BaseModel):
    name: str = Field(min_length=3, max_length=255)
    template_name: str = Field(min_length=1, max_length=512, pattern=r"^[a-z0-9_]+$")
    template_language: str = Field(default="en", max_length=20)
    template_components: list[dict[str, Any]] = Field(default_factory=list)
    category: TemplateCategory
    customer_ids: list[uuid.UUID] = Field(min_length=1, max_length=10_000)
    scheduled_at: datetime | None = None
    notes: str | None = Field(default=None, max_length=2000)


class CampaignRead(ORMModel):
    id: uuid.UUID
    name: str
    template_name: str
    template_language: str
    category: str
    status: str
    created_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    approved_at: datetime | None
    scheduled_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    notes: str | None


class CampaignDetail(CampaignRead):
    recipient_counts: dict[str, int] = Field(default_factory=dict)


class CampaignCreateResponse(CampaignRead):
    eligible_recipients: int
    excluded_recipients: dict[str, int]
