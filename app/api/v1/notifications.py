"""Staff notification inbox (takeover alerts, escalations, delivery failures)."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.api.deps import SessionDep, StaffDep
from app.core.exceptions import NotFoundError
from app.models import StaffNotification
from app.schemas.conversation import NotificationRead
from app.services.notifications import NotificationService
from app.utils.pagination import Page, PageParams, page_params, paginate

router = APIRouter(prefix="/notifications", tags=["notifications"])
PageDep = Annotated[PageParams, Depends(page_params)]


@router.get("", response_model=Page[NotificationRead], summary="List staff notifications (newest first)")
async def list_notifications(session: SessionDep, _: StaffDep, params: PageDep, unread: bool = False,
                             conversation_id: uuid.UUID | None = None) -> dict[str, Any]:
    stmt = NotificationService(session).list_query(unread_only=unread, conversation_id=conversation_id)
    items, total = await paginate(session, stmt, params)
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size}


@router.post("/{notification_id}/read", response_model=NotificationRead, summary="Mark a notification as read")
async def mark_read(notification_id: uuid.UUID, session: SessionDep, user: StaffDep) -> StaffNotification:
    notification = await NotificationService(session).mark_read(notification_id, user.id)
    if notification is None:
        raise NotFoundError("Notification not found")
    await session.commit()
    return notification
