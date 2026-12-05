"""Conversation listing, human takeover controls and staff messaging."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import ContainerDep, SessionDep, StaffDep
from app.core.constants import SenderType, TakeoverAction
from app.core.exceptions import NotFoundError
from app.models import Conversation, Customer, HumanTakeoverLog, Message
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.schemas.conversation import ConversationRead, ModeChangeRequest, TakeoverLogRead, TakeoverRequest
from app.schemas.message import MessageRead, SendMessageRequest
from app.services.audit import record_audit
from app.services.conversations.human_handoff import HumanHandoffService
from app.services.whatsapp.messaging import MessagingService, OutboundRequest, get_message_status
from app.utils.pagination import Page, PageParams, page_params, paginate

router = APIRouter(prefix="/conversations", tags=["conversations"])
PageDep = Annotated[PageParams, Depends(page_params)]


async def _get(session: SessionDep, conversation_id: uuid.UUID) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        raise NotFoundError("Conversation not found")
    return conversation


@router.get("", response_model=Page[ConversationRead])
async def list_conversations(
    session: SessionDep, _: StaffDep, params: PageDep,
    mode: str | None = Query(None, pattern="^(AI_ACTIVE|HUMAN_ACTIVE|PAUSED|CLOSED)$"),
    status: str | None = Query(None, pattern="^(OPEN|CLOSED)$"),
    needs_attention: bool | None = None,
) -> dict[str, Any]:
    stmt = ConversationRepository(session).list_query(mode=mode, status=status, needs_attention=needs_attention)
    items, total = await paginate(session, stmt, params)
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size}


@router.get("/{conversation_id}", response_model=ConversationRead)
async def get_conversation(conversation_id: uuid.UUID, session: SessionDep, _: StaffDep) -> Conversation:
    return await _get(session, conversation_id)


@router.get("/{conversation_id}/messages", response_model=Page[MessageRead])
async def list_messages(conversation_id: uuid.UUID, session: SessionDep, _: StaffDep, params: PageDep) -> dict[str, Any]:
    await _get(session, conversation_id)
    items, total = await paginate(session, MessageRepository(session).list_for_conversation(conversation_id), params)
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size}


@router.get("/{conversation_id}/takeover-history", response_model=Page[TakeoverLogRead])
async def takeover_history(conversation_id: uuid.UUID, session: SessionDep, _: StaffDep,
                           params: PageDep) -> dict[str, Any]:
    await _get(session, conversation_id)
    stmt = ConversationRepository(session).takeover_history_query(conversation_id)
    items, total = await paginate(session, stmt, params)
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size}


async def _transition(session: SessionDep, user: StaffDep, conversation_id: uuid.UUID, action: TakeoverAction,
                      reason: str | None, assign: bool = False) -> Conversation:
    conversation = await HumanHandoffService(session).apply(
        conversation_id, action, staff_id=user.id, reason=reason, assign=assign, commit=False)
    record_audit(session, actor_id=user.id, action=f"conversation.{action.value.lower()}",
                 entity_type="conversation", entity_id=conversation_id, details={"reason": reason})
    await session.commit()
    return conversation


@router.post("/{conversation_id}/takeover", response_model=ConversationRead,
             summary="Human takeover: AI stops replying immediately")
async def takeover(conversation_id: uuid.UUID, session: SessionDep, user: StaffDep,
                   body: TakeoverRequest | None = None) -> Conversation:
    body = body or TakeoverRequest()
    return await _transition(session, user, conversation_id, TakeoverAction.TAKEOVER, body.reason, body.assign_to_self)


@router.post("/{conversation_id}/release", response_model=ConversationRead, summary="Return control to AI")
async def release(conversation_id: uuid.UUID, session: SessionDep, user: StaffDep,
                  body: ModeChangeRequest | None = None) -> Conversation:
    return await _transition(session, user, conversation_id, TakeoverAction.RELEASE, (body or ModeChangeRequest()).reason)


@router.post("/{conversation_id}/pause", response_model=ConversationRead, summary="Pause all automation")
async def pause(conversation_id: uuid.UUID, session: SessionDep, user: StaffDep,
                body: ModeChangeRequest | None = None) -> Conversation:
    return await _transition(session, user, conversation_id, TakeoverAction.PAUSE, (body or ModeChangeRequest()).reason)


@router.post("/{conversation_id}/resume", response_model=ConversationRead, summary="Resume AI automation")
async def resume(conversation_id: uuid.UUID, session: SessionDep, user: StaffDep,
                 body: ModeChangeRequest | None = None) -> Conversation:
    return await _transition(session, user, conversation_id, TakeoverAction.RESUME, (body or ModeChangeRequest()).reason)


@router.post("/{conversation_id}/close", response_model=ConversationRead, summary="Close the conversation")
async def close(conversation_id: uuid.UUID, session: SessionDep, user: StaffDep,
                body: ModeChangeRequest | None = None) -> Conversation:
    return await _transition(session, user, conversation_id, TakeoverAction.CLOSE, (body or ModeChangeRequest()).reason)


@router.post("/{conversation_id}/send-message", summary="Staff sends a WhatsApp message")
async def send_message(conversation_id: uuid.UUID, body: SendMessageRequest, session: SessionDep, user: StaffDep,
                       container: ContainerDep) -> dict[str, Any]:
    conversation = await _get(session, conversation_id)
    customer = await session.get(Customer, conversation.customer_id)
    assert customer is not None
    key = f"staff:{conversation.id}:{body.idempotency_key or uuid.uuid4().hex}"
    outcome = await MessagingService(session, container.whatsapp, container.settings).deliver(
        conversation, customer, OutboundRequest(
            kind=body.type, text=body.text, template_name=body.template_name,
            template_language=body.template_language, template_components=body.template_components,
            media_id=body.media_id, media_link=body.media_link, caption=body.caption, filename=body.filename,
            latitude=body.latitude, longitude=body.longitude, location_name=body.location_name,
            location_address=body.location_address, idempotency_key=key, sender_type=SenderType.STAFF,
            staff_id=user.id,
        ),
    )
    message: Message | None = outcome.message
    record_audit(session, actor_id=user.id, action="conversation.send_message", entity_type="conversation",
                 entity_id=conversation.id, details={"type": body.type, "result": outcome.reason})
    await session.commit()
    return {"sent": outcome.sent, "result": outcome.reason,
            "message": get_message_status(message) if message else None,
            "mock": container.whatsapp.is_mock}


_ = HumanTakeoverLog  # re-exported for OpenAPI clarity
