"""Lead management."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import SessionDep, StaffDep
from app.core.exceptions import ConflictError, NotFoundError
from app.models import Conversation, Customer, Lead, StaffUser
from app.repositories.leads import LeadRepository
from app.schemas.lead import LeadAssign, LeadCreate, LeadRead, LeadUpdate
from app.services.audit import record_audit
from app.utils.pagination import Page, PageParams, page_params, paginate

router = APIRouter(prefix="/leads", tags=["leads"])
PageDep = Annotated[PageParams, Depends(page_params)]


async def _get(session: SessionDep, lead_id: uuid.UUID) -> Lead:
    lead = await session.get(Lead, lead_id)
    if lead is None:
        raise NotFoundError("Lead not found")
    return lead


@router.get("", response_model=Page[LeadRead])
async def list_leads(session: SessionDep, _: StaffDep, params: PageDep,
                     status_: str | None = Query(None, alias="status", max_length=30),
                     assigned_to: uuid.UUID | None = None,
                     min_score: int | None = Query(None, ge=0, le=100)) -> dict[str, Any]:
    stmt = LeadRepository(session).list_query(status=status_, assigned_to=assigned_to, min_score=min_score)
    items, total = await paginate(session, stmt, params)
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size}


@router.get("/{lead_id}", response_model=LeadRead)
async def get_lead(lead_id: uuid.UUID, session: SessionDep, _: StaffDep) -> Lead:
    return await _get(session, lead_id)


@router.post("", response_model=LeadRead, status_code=status.HTTP_201_CREATED)
async def create_lead(body: LeadCreate, session: SessionDep, user: StaffDep) -> Lead:
    if await session.get(Customer, body.customer_id) is None:
        raise NotFoundError("Customer not found")
    if body.conversation_id:
        if await session.get(Conversation, body.conversation_id) is None:
            raise NotFoundError("Conversation not found")
        if await LeadRepository(session).get_by_conversation(body.conversation_id):
            raise ConflictError("A lead already exists for this conversation")
    lead = Lead(**body.model_dump(), source="STAFF")
    session.add(lead)
    await session.flush()
    record_audit(session, actor_id=user.id, action="lead.create", entity_type="lead", entity_id=lead.id)
    await session.commit()
    return lead


@router.patch("/{lead_id}", response_model=LeadRead)
async def update_lead(lead_id: uuid.UUID, body: LeadUpdate, session: SessionDep, user: StaffDep) -> Lead:
    lead = await _get(session, lead_id)
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(lead, key, value.value if hasattr(value, "value") else value)
    record_audit(session, actor_id=user.id, action="lead.update", entity_type="lead", entity_id=lead.id,
                 details={"fields": sorted(changes)})
    await session.commit()
    return lead


@router.post("/{lead_id}/assign", response_model=LeadRead)
async def assign_lead(lead_id: uuid.UUID, body: LeadAssign, session: SessionDep, user: StaffDep) -> Lead:
    lead = await _get(session, lead_id)
    staff = await session.get(StaffUser, body.staff_id)
    if staff is None or not staff.active:
        raise NotFoundError("Staff user not found")
    lead.assigned_to = staff.id
    record_audit(session, actor_id=user.id, action="lead.assign", entity_type="lead", entity_id=lead.id,
                 details={"assigned_to": str(staff.id)})
    await session.commit()
    return lead
