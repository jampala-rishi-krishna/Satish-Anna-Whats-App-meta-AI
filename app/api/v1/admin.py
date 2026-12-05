"""Admin: webhook event inspection/retry and staff user management."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select

from app.api.deps import AdminDep, QueueDep, SessionDep
from app.core.constants import WebhookProcessingStatus as WS
from app.core.exceptions import ConflictError, NotFoundError
from app.core.security import hash_password
from app.models import StaffUser, WebhookEvent
from app.repositories.webhooks import WebhookRepository
from app.schemas.auth import StaffCreate, StaffRead, StaffUpdate
from app.schemas.webhook import WebhookEventRead, WebhookEventSummary
from app.services.audit import record_audit
from app.utils.pagination import Page, PageParams, page_params, paginate

router = APIRouter(prefix="/admin", tags=["admin"])
PageDep = Annotated[PageParams, Depends(page_params)]


@router.get("/webhooks", response_model=Page[WebhookEventSummary])
async def list_webhooks(session: SessionDep, _: AdminDep, params: PageDep,
                        status_: str | None = Query(None, alias="status", max_length=20),
                        event_type: str | None = Query(None, max_length=30)) -> dict[str, Any]:
    items, total = await paginate(session, WebhookRepository(session).list_query(status=status_,
                                                                                event_type=event_type), params)
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size}


@router.get("/webhooks/{event_id}", response_model=WebhookEventRead)
async def get_webhook(event_id: uuid.UUID, session: SessionDep, _: AdminDep) -> WebhookEvent:
    event = await session.get(WebhookEvent, event_id)
    if event is None:
        raise NotFoundError("Webhook event not found")
    return event


@router.post("/webhooks/{event_id}/retry", response_model=WebhookEventSummary,
             summary="Retry a FAILED/DEAD event (idempotent: replies are never duplicated)")
async def retry_webhook(event_id: uuid.UUID, session: SessionDep, user: AdminDep, queue: QueueDep) -> WebhookEvent:
    event = await session.get(WebhookEvent, event_id)
    if event is None:
        raise NotFoundError("Webhook event not found")
    if event.processing_status not in (WS.FAILED.value, WS.DEAD.value):
        raise ConflictError(f"Only FAILED or DEAD events can be retried (status={event.processing_status})")
    event.processing_status, event.retry_count, event.error = WS.RECEIVED.value, 0, None
    record_audit(session, actor_id=user.id, action="webhook.retry", entity_type="webhook_event", entity_id=event.id)
    await session.commit()
    await queue.enqueue(event.id)
    return event


@router.get("/users", response_model=list[StaffRead])
async def list_users(session: SessionDep, _: AdminDep) -> list[StaffUser]:
    return list((await session.execute(select(StaffUser).order_by(StaffUser.email))).scalars().all())


@router.post("/users", response_model=StaffRead, status_code=status.HTTP_201_CREATED)
async def create_user(body: StaffCreate, session: SessionDep, user: AdminDep) -> StaffUser:
    if await session.scalar(select(StaffUser).where(func.lower(StaffUser.email) == body.email.lower())):
        raise ConflictError("A user with this email already exists")
    staff = StaffUser(email=body.email.lower(), full_name=body.full_name, password_hash=hash_password(body.password),
                      role=body.role.value)
    session.add(staff)
    await session.flush()
    record_audit(session, actor_id=user.id, action="staff.create", entity_type="staff_user", entity_id=staff.id,
                 details={"role": body.role.value})
    await session.commit()
    return staff


@router.patch("/users/{user_id}", response_model=StaffRead)
async def update_user(user_id: uuid.UUID, body: StaffUpdate, session: SessionDep, admin: AdminDep) -> StaffUser:
    staff = await session.get(StaffUser, user_id)
    if staff is None:
        raise NotFoundError("Staff user not found")
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(staff, key, value.value if hasattr(value, "value") else value)
    if "role" in changes or changes.get("active") is False:
        staff.token_version += 1  # revoke existing tokens on privilege change / deactivation
    record_audit(session, actor_id=admin.id, action="staff.update", entity_type="staff_user", entity_id=staff.id,
                 details={"fields": sorted(changes)})
    await session.commit()
    return staff
