from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import ORMModel


class MessageRead(ORMModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    customer_id: uuid.UUID
    meta_message_id: str | None
    direction: str
    sender_type: str
    message_type: str
    text_content: str | None
    media_id: str | None
    delivery_status: str
    error: str | None
    is_ai_generated: bool
    created_at: datetime
    sent_at: datetime | None
    delivered_at: datetime | None
    read_at: datetime | None


class SendMessageRequest(BaseModel):
    """Staff-initiated outbound message.

    Free-form types (text/image/document/location) are only allowed inside the 24h customer
    service window. Outside it, an approved template is required.
    """

    type: Literal["text", "template", "image", "document", "location"] = "text"
    text: str | None = Field(default=None, max_length=4096)
    template_name: str | None = Field(default=None, max_length=512)
    template_language: str = Field(default="en", max_length=20)
    template_components: list[dict[str, Any]] = Field(default_factory=list)
    media_id: str | None = Field(default=None, max_length=255)
    media_link: str | None = Field(default=None, max_length=2048, pattern=r"^https://")
    caption: str | None = Field(default=None, max_length=1024)
    filename: str | None = Field(default=None, max_length=255)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    location_name: str | None = Field(default=None, max_length=255)
    location_address: str | None = Field(default=None, max_length=500)
    idempotency_key: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _check(self) -> SendMessageRequest:
        if self.type == "text" and not (self.text and self.text.strip()):
            raise ValueError("text is required for type=text")
        if self.type == "template" and not self.template_name:
            raise ValueError("template_name is required for type=template")
        if self.type in ("image", "document") and not (self.media_id or self.media_link):
            raise ValueError("media_id or media_link is required for media messages")
        if self.type == "location" and (self.latitude is None or self.longitude is None):
            raise ValueError("latitude and longitude are required for type=location")
        return self
