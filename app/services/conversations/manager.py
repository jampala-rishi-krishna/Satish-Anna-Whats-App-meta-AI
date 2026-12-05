"""Conversation lifecycle: inbound messages, Coexistence echoes, status updates, auto-release."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.constants import (
    AutomationMode,
    ConsentStatus,
    DeliveryStatus,
    MessageDirection,
    SenderType,
    TakeoverAction,
)
from app.core.exceptions import ConflictError
from app.core.logging import get_logger
from app.models import Conversation, Customer, Message
from app.models.base import utcnow
from app.models.notification import NotificationType
from app.repositories.conversations import ConversationRepository
from app.repositories.customers import CustomerRepository
from app.repositories.messages import MessageRepository
from app.services.conversations.human_handoff import HumanHandoffService
from app.services.notifications import NotificationService
from app.services.whatsapp.webhook_parser import InboundMessage
from app.utils.dates import ensure_utc, from_unix, service_window_end
from app.utils.language import detect_language
from app.utils.phone_numbers import normalize_wa_id

logger = get_logger(__name__)


@dataclass(slots=True)
class InboundContext:
    customer: Customer
    conversation: Conversation
    message: Message
    created: bool  # False => duplicate delivery of a message we already stored


class ConversationManager:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.customers = CustomerRepository(session)
        self.conversations = ConversationRepository(session)
        self.messages = MessageRepository(session)

    async def _open_conversation(self, customer: Customer, phone_number_id: str | None) -> Conversation:
        conversation, created = await self.conversations.get_or_create_open(customer.id, phone_number_id)
        if created and not self.settings.reopen_closed_conversations:
            # Reopening rule: when automatic reopening is disabled, new conversations wait for staff.
            conversation.automation_mode = AutomationMode.PAUSED.value
            conversation.needs_attention = True
        return conversation

    async def record_inbound(self, inbound: InboundMessage, source_event_id: uuid.UUID | None) -> InboundContext:
        wa_id = normalize_wa_id(inbound.wa_id, default_country_code="") or inbound.wa_id
        customer = await self.customers.get_or_create(wa_id, inbound.profile_name)
        conversation = await self._open_conversation(customer, inbound.phone_number_id)
        received_at = from_unix(inbound.timestamp) or utcnow()
        message, created = await self.messages.insert_if_absent({
            "conversation_id": conversation.id,
            "customer_id": customer.id,
            "meta_message_id": inbound.message_id,
            "direction": MessageDirection.INBOUND.value,
            "sender_type": SenderType.CUSTOMER.value,
            "message_type": inbound.message_type,
            "text_content": inbound.text,
            "media_id": inbound.media_id,
            "delivery_status": DeliveryStatus.RECEIVED.value,
            "is_ai_generated": False,
            "source_event_id": source_event_id,
            "created_at": received_at,
        })
        if created:
            conversation.last_message_at = received_at
            conversation.last_customer_message_at = received_at
            conversation.service_window_expires_at = service_window_end(received_at, self.settings.service_window_hours)
            # Mirror the language of the latest message (ambiguous short texts keep the previous one).
            customer.preferred_language = detect_language(inbound.text, customer.preferred_language)
            if conversation.automation_mode == AutomationMode.HUMAN_ACTIVE.value:
                # Staff are handling this chat: alert them (one unread alert per conversation).
                conversation.needs_attention = True
                await NotificationService(self.session, self.settings).notify(
                    NotificationType.CUSTOMER_MESSAGE_WHILE_HUMAN_ACTIVE, conversation,
                    details={"message_type": inbound.message_type, "preview": (inbound.text or "")[:120]})
        await self.session.commit()
        return InboundContext(customer=customer, conversation=conversation, message=message, created=created)

    async def record_echo(self, payload: dict[str, Any], source_event_id: uuid.UUID | None,
                          takeover_on_reply: bool) -> Conversation | None:
        """Coexistence: a message the business sent from the WhatsApp Business app.

        Stored as sender_type=BUSINESS_APP. If configured, it switches the conversation to
        HUMAN_ACTIVE so the AI stops replying while staff handle it from the phone.
        """
        echo = payload.get("echo") or {}
        to = normalize_wa_id(echo.get("to"), default_country_code="") or echo.get("to")
        if not to or not echo.get("id"):
            return None
        customer = await self.customers.get_or_create(to)
        conversation = await self._open_conversation(customer, (payload.get("metadata") or {}).get("phone_number_id"))
        mtype = echo.get("type") or "text"
        text = (echo.get("text") or {}).get("body") if mtype == "text" else f"[{mtype}]"
        sent_at = from_unix(echo.get("timestamp")) or utcnow()
        _, created = await self.messages.insert_if_absent({
            "conversation_id": conversation.id,
            "customer_id": customer.id,
            "meta_message_id": str(echo["id"]),
            "direction": MessageDirection.OUTBOUND.value,
            "sender_type": SenderType.BUSINESS_APP.value,
            "message_type": mtype,
            "text_content": text,
            "delivery_status": DeliveryStatus.SENT.value,
            "is_ai_generated": False,
            "source_event_id": source_event_id,
            "sent_at": sent_at,
            "created_at": sent_at,
        })
        conversation.last_message_at = sent_at
        await self.session.commit()
        if created and takeover_on_reply and conversation.automation_mode == AutomationMode.AI_ACTIVE.value:
            try:
                await HumanHandoffService(self.session).apply(
                    conversation.id, TakeoverAction.BUSINESS_APP_REPLY,
                    reason="Staff replied from the WhatsApp Business app (Coexistence echo)",
                )
            except ConflictError:
                pass
        return conversation

    async def apply_status(self, payload: dict[str, Any]) -> Message | None:
        status = payload.get("status") or {}
        errors = status.get("errors") or []
        error = None
        if errors and isinstance(errors[0], dict):
            error = f"{errors[0].get('code')}: {errors[0].get('title') or errors[0].get('message')}"
        message = await self.messages.apply_status(
            str(status.get("id")), str(status.get("status", "")), from_unix(status.get("timestamp")), error
        )
        if message is not None and message.delivery_status == DeliveryStatus.FAILED.value:
            conversation = await self.conversations.get(message.conversation_id)
            if conversation:
                conversation.needs_attention = True
                await NotificationService(self.session, self.settings).notify(
                    NotificationType.DELIVERY_FAILED, conversation,
                    details={"message_id": str(message.id), "error": (error or "")[:200]})
        await self.session.commit()
        return message

    async def maybe_auto_release(self, conversation: Conversation, release_minutes: int) -> Conversation:
        """Timeout policy: return a HUMAN_ACTIVE conversation to AI after N minutes without staff
        activity (0 = never, the default). Staff activity = the takeover itself or any message
        sent by staff (API) or from the WhatsApp Business app. Customer messages never release."""
        if release_minutes <= 0 or conversation.automation_mode != AutomationMode.HUMAN_ACTIVE.value:
            return conversation
        last_staff_message = await self.session.scalar(
            select(func.max(Message.created_at)).where(
                Message.conversation_id == conversation.id,
                Message.direction == MessageDirection.OUTBOUND.value,
                Message.sender_type.in_([SenderType.STAFF.value, SenderType.BUSINESS_APP.value]),
            )
        )
        moments = [m for t in (conversation.taken_over_at, conversation.mode_changed_at, last_staff_message)
                   if (m := ensure_utc(t)) is not None]
        last_activity = max(moments) if moments else ensure_utc(conversation.updated_at)
        if last_activity and utcnow() - last_activity >= timedelta(minutes=release_minutes):
            try:
                return await HumanHandoffService(self.session).apply(
                    conversation.id, TakeoverAction.AUTO_RELEASE,
                    reason=f"No staff activity for {release_minutes} minutes",
                )
            except ConflictError:
                return conversation
        return conversation

    async def set_consent(self, customer: Customer, status: ConsentStatus, source: str) -> Customer:
        now = utcnow()
        customer.consent_status = status.value
        customer.consent_source = source[:100]
        if status == ConsentStatus.OPTED_OUT:
            customer.opt_out_timestamp = now
        else:
            customer.consent_timestamp = now
            customer.opt_out_timestamp = None
        await self.session.commit()
        return customer
