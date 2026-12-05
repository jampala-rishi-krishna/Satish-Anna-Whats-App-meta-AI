import hashlib
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.database import get_session
from app.models import (
    AutomationMode,
    Conversation,
    Customer,
    HumanTakeoverLog,
    Message,
    WebhookEvent,
)
from app.services import valid_signature

router = APIRouter()


@router.get("/health")
@router.get("/health/live")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(session: AsyncSession = Depends(get_session)) -> dict[str, str]:
    await session.execute(select(1))
    return {"status": "ready"}


@router.get("/health/providers")
async def providers(settings: Settings = Depends(get_settings)) -> dict[str, bool]:
    return {
        "nvidia_mistral_configured": bool(settings.nvidia_api_key),
        "jev_configured": bool(settings.jev_enabled and settings.typesafe_api_key),
    }


@router.get("/webhooks/whatsapp")
async def verify_webhook(request: Request, settings: Settings = Depends(get_settings)) -> Response:
    params = request.query_params
    if (
        params.get("hub.mode") == "subscribe"
        and settings.meta_verify_token
        and params.get("hub.verify_token") == settings.meta_verify_token
    ):
        return Response(params.get("hub.challenge", ""), media_type="text/plain")
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verification failed")


async def process_event(event_key: str, payload: dict, session_factory) -> None:
    async with session_factory() as session:
        event = await session.get(WebhookEvent, event_key)
        if not event or event.processing_status != "RECEIVED":
            return
        try:
            for entry in payload.get("entry", []):
                for change in entry.get("changes", []):
                    for value_message in change.get("value", {}).get("messages", []):
                        sender, message_id = value_message.get("from"), value_message.get("id")
                        text = value_message.get("text", {}).get("body")
                        if not sender or not message_id:
                            continue
                        customer = (
                            await session.execute(
                                select(Customer).where(Customer.whatsapp_id == sender)
                            )
                        ).scalar_one_or_none()
                        if not customer:
                            customer = Customer(whatsapp_id=sender, phone_number=sender)
                            session.add(customer)
                            await session.flush()
                        conversation = (
                            (
                                await session.execute(
                                    select(Conversation)
                                    .where(Conversation.customer_id == customer.id)
                                    .order_by(Conversation.created_at.desc())
                                )
                            )
                            .scalars()
                            .first()
                        )
                        if not conversation:
                            conversation = Conversation(customer_id=customer.id)
                            session.add(conversation)
                            await session.flush()
                        session.add(
                            Message(
                                conversation_id=conversation.id,
                                customer_id=customer.id,
                                meta_message_id=message_id,
                                direction="INBOUND",
                                sender_type="CUSTOMER",
                                text_content=text,
                            )
                        )
                        conversation.last_message_at = datetime.now(UTC)
            event.processing_status = "PROCESSED"
            await session.commit()
        except Exception as exc:
            event.processing_status = "FAILED"
            event.error = type(exc).__name__
            event.retry_count += 1
            await session.commit()


@router.post("/webhooks/whatsapp", status_code=status.HTTP_200_OK)
async def receive_webhook(
    request: Request,
    background: BackgroundTasks,
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_session),
) -> dict[str, bool]:
    raw = await request.body()
    if settings.app_env == "production" and not valid_signature(
        raw, request.headers.get("X-Hub-Signature-256"), settings.meta_app_secret
    ):
        raise HTTPException(status_code=403, detail="Invalid signature")
    payload = await request.json()
    key = hashlib.sha256(raw).hexdigest()
    event = WebhookEvent(deduplication_key=key, event_type="whatsapp", payload=payload)
    session.add(event)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        return {"accepted": True}
    from app.database import SessionLocal

    background.add_task(process_event, key, payload, SessionLocal)
    return {"accepted": True}


@router.get("/api/v1/conversations")
async def conversations(session: AsyncSession = Depends(get_session)):
    return (
        (
            await session.execute(
                select(Conversation).order_by(Conversation.created_at.desc()).limit(100)
            )
        )
        .scalars()
        .all()
    )


@router.post("/api/v1/conversations/{conversation_id}/mode/{mode}")
async def set_mode(
    conversation_id: str,
    mode: AutomationMode,
    reason: str | None = None,
    session: AsyncSession = Depends(get_session),
):
    conversation = await session.get(Conversation, conversation_id, with_for_update=True)
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    old = conversation.automation_mode
    conversation.automation_mode = mode
    session.add(
        HumanTakeoverLog(
            conversation_id=conversation.id,
            action="SET_MODE",
            previous_mode=old.value,
            new_mode=mode.value,
            reason=reason,
        )
    )
    await session.commit()
    return {"id": conversation_id, "automation_mode": mode}
