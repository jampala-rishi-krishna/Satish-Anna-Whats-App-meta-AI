"""Staff notification events (+ optional signed webhook to n8n / other staff tools).

* At most ONE unread notification per (conversation, type): enforced by a partial unique
  index, so 10 concurrent inbound messages during takeover produce a single alert.
* Payloads carry masked / minimal data only.
* The webhook is fire-and-forget with a timeout; failures are logged and counted, never
  raised into the message pipeline.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import uuid
from typing import Any

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import metrics
from app.core.config import Settings, get_settings
from app.core.logging import get_logger, mask_phone
from app.models import Conversation, Customer, StaffNotification
from app.models.base import utcnow
from app.models.notification import NotificationType
from app.services.privacy.pii import mask_pii
from app.utils.idempotency import insert_ignore_conflict

logger = get_logger(__name__)
_background: set[asyncio.Task[None]] = set()
EXTERNAL_PAYLOAD_KEYS = ("conversation_id", "customer", "automation_mode", "intent", "action", "message_type",
                         "message_id", "sender")


def sign_body(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def _post_webhook(url: str, body: bytes, headers: dict[str, str], timeout_seconds: float) -> None:
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.post(url, content=body, headers=headers)
        metrics.inc("notify_webhook", {"outcome": "ok" if response.is_success else f"http_{response.status_code}"})
        if not response.is_success:
            logger.warning("notify_webhook_rejected", extra={"http_status": response.status_code})
    except Exception as exc:
        metrics.inc("notify_webhook", {"outcome": "error"})
        logger.warning("notify_webhook_failed", extra={"error": type(exc).__name__})


class NotificationService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()

    async def notify(
        self,
        type_: NotificationType,
        conversation: Conversation,
        *,
        details: dict[str, Any] | None = None,
    ) -> bool:
        """Create a notification unless an unread one of this type exists. Caller commits.

        Returns True when a new notification was created.
        """
        customer = await self.session.get(Customer, conversation.customer_id)
        known = (customer.customer_name,) if customer and customer.customer_name else ()
        safe_details = {
            k: (mask_pii(v, known_names=known).text if isinstance(v, str) else v) for k, v in (details or {}).items()
        }
        # Internal staff inbox: no customer name (staff open the customer record via the
        # authenticated API); any message preview is PII-masked.
        payload: dict[str, Any] = {
            "conversation_id": str(conversation.id),
            "customer": mask_phone(customer.whatsapp_id) if customer else None,
            "automation_mode": conversation.automation_mode,
            "intent": conversation.intent,
            **safe_details,
        }
        notification_id = uuid.uuid4()
        created = await insert_ignore_conflict(
            self.session,
            StaffNotification.__table__,  # type: ignore[arg-type]
            {
                "id": notification_id,
                "conversation_id": conversation.id,
                "customer_id": conversation.customer_id,
                "type": type_.value,
                "payload": payload,
                "created_at": utcnow(),
            },
            ["conversation_id", "type"],
            index_where=text("read_at IS NULL"),
        )
        if not created:
            metrics.inc("staff_notifications_deduplicated", {"type": type_.value})
            return False
        metrics.inc("staff_notifications", {"type": type_.value})
        logger.info("staff_notification", extra={"type": type_.value, "conversation_id": str(conversation.id)})
        self._dispatch_webhook(notification_id, type_, payload)
        return True

    def _dispatch_webhook(self, notification_id: uuid.UUID, type_: NotificationType, payload: dict[str, Any]) -> None:
        url = self.settings.notify_webhook_url
        if not url:
            return
        # External tools (n8n) get minimum metadata only: never names, message text/previews or
        # free-text reasons, unless NOTIFY_WEBHOOK_INCLUDE_PREVIEW is explicitly enabled.
        external = {k: payload[k] for k in EXTERNAL_PAYLOAD_KEYS if k in payload}
        if self.settings.notify_webhook_include_preview and "preview" in payload:
            external["preview"] = payload["preview"]
        body = json.dumps({"id": str(notification_id), "type": type_.value, "created_at": utcnow().isoformat(),
                           "payload": external}, separators=(",", ":")).encode()
        headers = {"Content-Type": "application/json", "User-Agent": "h2h-backend-notify"}
        if self.settings.notify_webhook_secret:
            headers["X-H2H-Signature"] = sign_body(body, self.settings.notify_webhook_secret)
        try:
            task = asyncio.get_running_loop().create_task(
                _post_webhook(url, body, headers, self.settings.notify_webhook_timeout_seconds))
        except RuntimeError:
            return
        _background.add(task)
        task.add_done_callback(_background.discard)

    async def mark_read(self, notification_id: uuid.UUID, staff_id: uuid.UUID) -> StaffNotification | None:
        notification = await self.session.get(StaffNotification, notification_id)
        if notification is None:
            return None
        if notification.read_at is None:
            notification.read_at, notification.read_by = utcnow(), staff_id
        return notification

    def list_query(self, unread_only: bool = False, conversation_id: uuid.UUID | None = None):  # type: ignore[no-untyped-def]
        stmt = select(StaffNotification).order_by(StaffNotification.created_at.desc())
        if unread_only:
            stmt = stmt.where(StaffNotification.read_at.is_(None))
        if conversation_id:
            stmt = stmt.where(StaffNotification.conversation_id == conversation_id)
        return stmt


async def drain_webhooks() -> None:
    """Await in-flight webhook posts (tests / graceful shutdown)."""
    while _background:
        await asyncio.gather(*list(_background), return_exceptions=True)
