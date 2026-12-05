from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.schemas.common import ORMModel


class WebhookAck(BaseModel):
    accepted: bool = True
    events: int = 0
    duplicates: int = 0


class WebhookEventSummary(ORMModel):
    id: uuid.UUID
    deduplication_key: str
    event_type: str
    phone_number_id: str | None
    message_id: str | None
    processing_status: str
    retry_count: int
    error: str | None
    received_at: datetime
    processed_at: datetime | None


class WebhookEventRead(WebhookEventSummary):
    waba_id: str | None
    customer_wa_id: str | None
    payload: dict[str, Any]
