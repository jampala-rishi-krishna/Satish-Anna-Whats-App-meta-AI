"""Meta WhatsApp webhook endpoint: GET (verification) and POST (events) on /webhooks/whatsapp.

POST is acknowledged fast: verify signature -> parse -> persist (dedup) -> enqueue -> 200.
No LLM/Jev/Meta calls happen inside the request.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import JSONResponse, PlainTextResponse

from app.api.deps import QueueDep, SessionDep, SettingsDep
from app.core import metrics
from app.core.logging import get_logger
from app.core.security import constant_time_equals
from app.repositories.webhooks import WebhookRepository
from app.schemas.webhook import WebhookAck
from app.services.whatsapp.signature import verify_signature
from app.services.whatsapp.webhook_parser import parse_webhook

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
logger = get_logger(__name__)


@router.get("/whatsapp", summary="Meta webhook verification", response_class=PlainTextResponse)
async def verify_webhook(
    settings: SettingsDep,
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge", max_length=256),
) -> Response:
    if (
        hub_mode == "subscribe"
        and settings.meta_verify_token
        and constant_time_equals(hub_verify_token, settings.meta_verify_token)
        and hub_challenge is not None
    ):
        logger.info("webhook_verified")
        return PlainTextResponse(hub_challenge)
    metrics.inc("webhook_verification_failed")
    return PlainTextResponse("Forbidden", status_code=status.HTTP_403_FORBIDDEN)


@router.post("/whatsapp", summary="Meta webhook events", response_model=WebhookAck)
async def receive_webhook(request: Request, session: SessionDep, settings: SettingsDep, queue: QueueDep) -> Response:
    raw = await request.body()
    signature = request.headers.get("x-hub-signature-256")
    if settings.meta_app_secret:
        if not verify_signature(raw, signature, settings.meta_app_secret):
            metrics.inc("webhook_signature_invalid")
            logger.warning("webhook_invalid_signature")
            return JSONResponse(status_code=403, content={"error": {"code": "invalid_signature"}})
    elif settings.is_production:  # unreachable when startup validation passed; defence in depth
        return JSONResponse(status_code=403, content={"error": {"code": "signature_not_configured"}})
    else:
        logger.warning("webhook_signature_not_verified_dev_mode")

    try:
        body = json.loads(raw or b"{}")
    except (ValueError, UnicodeDecodeError):
        metrics.inc("webhook_malformed")
        return JSONResponse(status_code=400, content={"error": {"code": "malformed_json"}})

    events = parse_webhook(body)
    repo = WebhookRepository(session)
    new_ids = []
    for event in events:
        event_id = await repo.insert_if_new(event.to_row())
        if event_id is not None:
            new_ids.append(event_id)
    await session.commit()
    for event_id in new_ids:
        await queue.enqueue(event_id)
    duplicates = len(events) - len(new_ids)
    metrics.inc("webhook_events_received", value=len(events))
    if duplicates:
        metrics.inc("webhook_events_duplicate", value=duplicates)
    logger.info("webhook_received", extra={"events": len(events), "new": len(new_ids), "duplicates": duplicates})
    return JSONResponse(WebhookAck(events=len(new_ids), duplicates=duplicates).model_dump())
