"""Parse Meta WhatsApp webhook deliveries into individual, typed, deduplicable events.

Handled `field` values:
  * messages            -> value.messages[] (inbound), value.statuses[] (delivery status),
                           value.errors[] (account-level errors)
  * smb_message_echoes  -> value.message_echoes[] (Coexistence: sent from the Business app)
  * history, smb_app_state_sync, account_update, message_template_status_update
                        -> persisted for audit; not used to drive replies.

Malformed parts are skipped rather than failing the whole delivery.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.constants import WebhookEventType
from app.utils.idempotency import fingerprint


@dataclass(slots=True)
class ParsedEvent:
    event_type: WebhookEventType
    deduplication_key: str
    payload: dict[str, Any]
    waba_id: str | None = None
    phone_number_id: str | None = None
    customer_wa_id: str | None = None
    message_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_row(self) -> dict[str, Any]:
        return {
            "deduplication_key": self.deduplication_key[:255],
            "event_type": self.event_type.value,
            "waba_id": self.waba_id,
            "phone_number_id": self.phone_number_id,
            "customer_wa_id": self.customer_wa_id,
            "message_id": self.message_id,
            "payload": self.payload,
        }


_FIELD_TYPES = {
    "account_update": WebhookEventType.ACCOUNT_UPDATE,
    "message_template_status_update": WebhookEventType.TEMPLATE_STATUS,
    "history": WebhookEventType.HISTORY,
    "smb_app_state_sync": WebhookEventType.APP_STATE_SYNC,
}


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def parse_webhook(body: Any) -> list[ParsedEvent]:
    events: list[ParsedEvent] = []
    if not isinstance(body, dict) or body.get("object") not in (None, "whatsapp_business_account"):
        return events
    for entry in _list(body.get("entry")):
        entry = _dict(entry)
        waba_id = str(entry["id"]) if entry.get("id") else None
        for change in _list(entry.get("changes")):
            change = _dict(change)
            field_name = change.get("field") or "messages"
            value = _dict(change.get("value"))
            metadata = _dict(value.get("metadata"))
            phone_number_id = metadata.get("phone_number_id")
            common: dict[str, Any] = {"waba_id": waba_id, "phone_number_id": phone_number_id}

            if field_name == "messages":
                contacts = {
                    c.get("wa_id"): _dict(c.get("profile")).get("name")
                    for c in map(_dict, _list(value.get("contacts")))
                    if c.get("wa_id")
                }
                for msg in map(_dict, _list(value.get("messages"))):
                    if not msg.get("id") or not msg.get("from"):
                        continue
                    events.append(
                        ParsedEvent(
                            event_type=WebhookEventType.MESSAGE,
                            deduplication_key=f"msg:{msg['id']}",
                            payload={
                                "message": msg,
                                "profile_name": contacts.get(msg["from"]),
                                "metadata": metadata,
                            },
                            customer_wa_id=str(msg["from"]),
                            message_id=str(msg["id"]),
                            **common,
                        )
                    )
                for st in map(_dict, _list(value.get("statuses"))):
                    if not st.get("id") or not st.get("status"):
                        continue
                    events.append(
                        ParsedEvent(
                            event_type=WebhookEventType.STATUS,
                            deduplication_key=f"status:{st['id']}:{st['status']}",
                            payload={"status": st, "metadata": metadata},
                            customer_wa_id=st.get("recipient_id"),
                            message_id=str(st["id"]),
                            **common,
                        )
                    )
                for err in _list(value.get("errors")):
                    events.append(
                        ParsedEvent(
                            event_type=WebhookEventType.ERROR,
                            deduplication_key=f"error:{fingerprint([entry.get('id'), err])}",
                            payload={"error": err, "metadata": metadata},
                            **common,
                        )
                    )
            elif field_name == "smb_message_echoes":
                for echo in map(_dict, _list(value.get("message_echoes"))):
                    if not echo.get("id"):
                        continue
                    events.append(
                        ParsedEvent(
                            event_type=WebhookEventType.MESSAGE_ECHO,
                            deduplication_key=f"echo:{echo['id']}",
                            payload={"echo": echo, "metadata": metadata},
                            customer_wa_id=echo.get("to"),
                            message_id=str(echo["id"]),
                            **common,
                        )
                    )
            else:
                event_type = _FIELD_TYPES.get(field_name, WebhookEventType.UNKNOWN)
                events.append(
                    ParsedEvent(
                        event_type=event_type,
                        deduplication_key=f"{field_name}:{fingerprint(value)}",
                        payload={"field": field_name, "value": value},
                        **common,
                    )
                )
    return events


@dataclass(slots=True)
class InboundMessage:
    wa_id: str
    message_id: str
    message_type: str
    text: str | None
    media_id: str | None
    timestamp: str | None
    profile_name: str | None
    phone_number_id: str | None
    context_message_id: str | None


def extract_inbound(payload: dict[str, Any]) -> InboundMessage:
    msg = _dict(payload.get("message"))
    mtype = str(msg.get("type") or "unknown")
    text: str | None = None
    media_id: str | None = None
    if mtype == "text":
        text = _dict(msg.get("text")).get("body")
    elif mtype == "button":
        text = _dict(msg.get("button")).get("text")
    elif mtype == "interactive":
        inter = _dict(msg.get("interactive"))
        reply = _dict(inter.get("button_reply")) or _dict(inter.get("list_reply"))
        text = reply.get("title")
    elif mtype in ("image", "document", "audio", "video", "sticker"):
        media = _dict(msg.get(mtype))
        media_id = media.get("id")
        text = media.get("caption")
    elif mtype == "location":
        loc = _dict(msg.get("location"))
        text = f"[location] {loc.get('name') or ''} {loc.get('address') or ''}".strip()
    return InboundMessage(
        wa_id=str(msg.get("from")),
        message_id=str(msg.get("id")),
        message_type=mtype,
        text=(text or None) and str(text)[:4096],
        media_id=media_id,
        timestamp=msg.get("timestamp"),
        profile_name=payload.get("profile_name"),
        phone_number_id=_dict(payload.get("metadata")).get("phone_number_id"),
        context_message_id=_dict(msg.get("context")).get("id"),
    )
