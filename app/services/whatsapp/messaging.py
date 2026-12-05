"""Policy-aware, idempotent outbound messaging.

Every outbound message goes through `MessagingService.deliver`, which:
  1. validates the recipient,
  2. enforces the 24h customer-service window (free-form needs an open window; otherwise an
     approved template is required),
  3. enforces marketing opt-out,
  4. reserves an idempotency key in the DB *before* calling Meta (at-most-once sending),
  5. optionally re-checks automation mode under a row lock (AI replies),
  6. calls the Graph API and records the WhatsApp message ID / failure.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import metrics
from app.core.config import Settings
from app.core.constants import AutomationMode, DeliveryStatus, MessageDirection, SenderType
from app.core.exceptions import PolicyViolationError, ProviderError
from app.core.logging import get_logger
from app.models import Conversation, Customer, Message
from app.models.base import utcnow
from app.models.notification import NotificationType
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.services.notifications import NotificationService
from app.services.whatsapp.client import SendResult, WhatsAppClient
from app.services.whatsapp.templates import validate_template
from app.utils.dates import is_within_window
from app.utils.phone_numbers import is_valid_wa_id

logger = get_logger(__name__)

OutboundKind = Literal["text", "template", "image", "document", "location"]


@dataclass(slots=True)
class OutboundRequest:
    kind: OutboundKind
    idempotency_key: str
    sender_type: SenderType
    text: str | None = None
    template_name: str | None = None
    template_language: str = "en"
    template_components: list[dict[str, Any]] = field(default_factory=list)
    template_category: str | None = None
    media_id: str | None = None
    media_link: str | None = None
    caption: str | None = None
    filename: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    location_name: str | None = None
    location_address: str | None = None
    is_ai_generated: bool = False
    staff_id: uuid.UUID | None = None
    source_event_id: uuid.UUID | None = None
    marketing: bool = False
    # When set, the send is aborted unless the conversation is still in this mode.
    require_mode: AutomationMode | None = None


@dataclass(slots=True)
class DeliveryOutcome:
    message: Message | None
    sent: bool
    reason: str


def validate_recipient(customer: Customer) -> None:
    if not is_valid_wa_id(customer.whatsapp_id):
        raise PolicyViolationError("Recipient WhatsApp ID is invalid", code="invalid_recipient")


def service_window_open(conversation: Conversation) -> bool:
    return is_within_window(conversation.service_window_expires_at)


def get_message_status(message: Message) -> dict[str, Any]:
    """Delivery status as last reported by Meta status webhooks (Meta has no status GET API)."""
    return {
        "message_id": str(message.id),
        "meta_message_id": message.meta_message_id,
        "delivery_status": message.delivery_status,
        "sent_at": message.sent_at,
        "delivered_at": message.delivered_at,
        "read_at": message.read_at,
        "error": message.error,
    }


class MessagingService:
    def __init__(self, session: AsyncSession, client: WhatsAppClient, settings: Settings) -> None:
        self.session = session
        self.client = client
        self.settings = settings
        self.messages = MessageRepository(session)
        self.conversations = ConversationRepository(session)

    async def check_policy(self, conversation: Conversation, customer: Customer, req: OutboundRequest) -> None:
        validate_recipient(customer)
        if req.marketing and customer.is_opted_out:
            raise PolicyViolationError("Customer has opted out of marketing messages", code="opted_out")
        if req.kind != "template" and not service_window_open(conversation):
            raise PolicyViolationError(
                "The 24-hour customer service window is closed; use an approved template",
                code="template_required",
            )
        if req.kind == "template":
            assert req.template_name
            await validate_template(self.client, req.template_name, req.template_language, req.template_category)

    def _summary_text(self, req: OutboundRequest) -> str | None:
        if req.kind == "text":
            return req.text
        if req.kind == "template":
            return f"[template:{req.template_name}]"
        if req.kind == "location":
            return f"[location] {req.location_name or ''} {req.location_address or ''}".strip()
        return req.caption or f"[{req.kind}]"

    async def deliver(self, conversation: Conversation, customer: Customer, req: OutboundRequest) -> DeliveryOutcome:
        await self.check_policy(conversation, customer, req)

        message, created = await self.messages.reserve_outbound(
            {
                "conversation_id": conversation.id,
                "customer_id": customer.id,
                "idempotency_key": req.idempotency_key,
                "direction": MessageDirection.OUTBOUND.value,
                "sender_type": req.sender_type.value,
                "sender_staff_id": req.staff_id,
                "message_type": req.kind,
                "text_content": self._summary_text(req),
                "media_id": req.media_id,
                "delivery_status": DeliveryStatus.PENDING.value,
                "is_ai_generated": req.is_ai_generated,
                "source_event_id": req.source_event_id,
            }
        )
        if not created:
            await self.session.commit()
            metrics.inc("outbound_duplicate_suppressed")
            return DeliveryOutcome(message=message, sent=False, reason="duplicate")

        if req.require_mode is not None:
            locked = await self.conversations.get_for_update(conversation.id)
            if locked is None or locked.automation_mode != req.require_mode.value:
                message.delivery_status = DeliveryStatus.SKIPPED.value
                message.error = f"automation_mode_changed:{locked.automation_mode if locked else 'missing'}"
                await self.session.commit()
                metrics.inc("outbound_skipped_mode_changed")
                return DeliveryOutcome(message=message, sent=False, reason="mode_changed")

        # Persist the reservation before the network call: if we crash after Meta accepts the
        # message, a retry finds the key and does not send again.
        await self.session.commit()

        try:
            result = await self._dispatch(customer.whatsapp_id, req)
        except ProviderError as exc:
            message.delivery_status = DeliveryStatus.FAILED.value
            message.error = (exc.code or "provider_error")[:200]
            conversation.needs_attention = True
            await NotificationService(self.session, self.settings).notify(
                NotificationType.DELIVERY_FAILED, conversation,
                details={"message_id": str(message.id), "error": message.error, "sender": req.sender_type.value})
            await self.session.commit()
            metrics.inc("outbound_failed", {"reason": exc.code or "provider_error"})
            logger.warning("outbound_send_failed", extra={"code": exc.code, "retryable": exc.retryable})
            return DeliveryOutcome(message=message, sent=False, reason=exc.code or "provider_error")

        now = utcnow()
        message.meta_message_id = result.message_id
        message.delivery_status = DeliveryStatus.SENT.value
        message.sent_at = now
        conversation.last_message_at = now
        await self.session.commit()
        metrics.inc("outbound_sent", {"sender": req.sender_type.value, "mock": str(result.mock).lower()})
        return DeliveryOutcome(message=message, sent=True, reason="sent")

    async def _dispatch(self, to: str, req: OutboundRequest) -> SendResult:
        if req.kind == "text":
            return await self.client.send_text_message(to, req.text or "")
        if req.kind == "template":
            return await self.client.send_template_message(
                to, req.template_name or "", req.template_language, req.template_components
            )
        if req.kind in ("image", "document"):
            return await self.client.send_media_message(
                to, req.kind, media_id=req.media_id, link=req.media_link, caption=req.caption, filename=req.filename
            )
        if req.kind == "location":
            assert req.latitude is not None and req.longitude is not None
            return await self.client.send_location_message(
                to, req.latitude, req.longitude, req.location_name, req.location_address
            )
        raise ValueError(f"unsupported kind {req.kind}")
