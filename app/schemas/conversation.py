from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class ConversationRead(ORMModel):
    id: uuid.UUID
    customer_id: uuid.UUID
    branch_id: uuid.UUID | None
    whatsapp_phone_number_id: str | None
    status: str
    automation_mode: str
    assigned_staff_id: uuid.UUID | None
    taken_over_at: datetime | None = None
    taken_over_by: uuid.UUID | None = None
    released_at: datetime | None = None
    last_message_at: datetime | None
    last_customer_message_at: datetime | None
    service_window_expires_at: datetime | None
    intent: str | None
    lead_score: int | None
    needs_attention: bool
    created_at: datetime
    updated_at: datetime


class ModeChangeRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class TakeoverRequest(ModeChangeRequest):
    assign_to_self: bool = True


class TakeoverLogRead(ORMModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    staff_id: uuid.UUID | None
    action: str
    previous_mode: str
    new_mode: str
    reason: str | None
    created_at: datetime


class NotificationRead(ORMModel):
    id: uuid.UUID
    conversation_id: uuid.UUID | None
    customer_id: uuid.UUID | None
    type: str
    payload: dict[str, Any]
    created_at: datetime
    read_at: datetime | None
    read_by: uuid.UUID | None
