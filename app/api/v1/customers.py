"""Customer records and consent management."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import SessionDep, SettingsDep, StaffDep
from app.core.constants import ConsentStatus
from app.core.exceptions import NotFoundError
from app.models import Customer
from app.repositories.conversations import ConversationRepository
from app.repositories.customers import CustomerRepository
from app.schemas.conversation import ConversationRead
from app.schemas.customer import ConsentChange, CustomerRead, CustomerUpdate
from app.services.audit import record_audit
from app.services.conversations.manager import ConversationManager
from app.utils.pagination import Page, PageParams, page_params, paginate

router = APIRouter(prefix="/customers", tags=["customers"])
PageDep = Annotated[PageParams, Depends(page_params)]


async def _get(session: SessionDep, customer_id: uuid.UUID) -> Customer:
    customer = await session.get(Customer, customer_id)
    if customer is None:
        raise NotFoundError("Customer not found")
    return customer


@router.get("", response_model=Page[CustomerRead])
async def list_customers(session: SessionDep, _: StaffDep, params: PageDep,
                         search: str | None = Query(None, max_length=64),
                         consent: str | None = Query(None, pattern="^(UNKNOWN|OPTED_IN|OPTED_OUT)$")) -> dict[str, Any]:
    items, total = await paginate(session, CustomerRepository(session).list_query(search, consent), params)
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size}


@router.get("/{customer_id}", response_model=CustomerRead)
async def get_customer(customer_id: uuid.UUID, session: SessionDep, _: StaffDep) -> Customer:
    return await _get(session, customer_id)


@router.patch("/{customer_id}", response_model=CustomerRead)
async def update_customer(customer_id: uuid.UUID, body: CustomerUpdate, session: SessionDep, user: StaffDep) -> Customer:
    customer = await _get(session, customer_id)
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(customer, key, value)
    record_audit(session, actor_id=user.id, action="customer.update", entity_type="customer", entity_id=customer.id,
                 details={"fields": sorted(changes)})
    await session.commit()
    return customer


@router.get("/{customer_id}/conversations", response_model=Page[ConversationRead])
async def customer_conversations(customer_id: uuid.UUID, session: SessionDep, _: StaffDep,
                                 params: PageDep) -> dict[str, Any]:
    await _get(session, customer_id)
    items, total = await paginate(session, ConversationRepository(session).list_query(customer_id=customer_id), params)
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size}


@router.post("/{customer_id}/opt-out", response_model=CustomerRead, summary="Record marketing opt-out")
async def opt_out(customer_id: uuid.UUID, session: SessionDep, settings: SettingsDep, user: StaffDep,
                  body: ConsentChange | None = None) -> Customer:
    body = body or ConsentChange()
    customer = await _get(session, customer_id)
    record_audit(session, actor_id=user.id, action="customer.opt_out", entity_type="customer",
                 entity_id=customer.id, details={"source": body.source, "note": body.note})
    return await ConversationManager(session, settings).set_consent(customer, ConsentStatus.OPTED_OUT, body.source)


@router.post("/{customer_id}/opt-in", response_model=CustomerRead,
             summary="Record explicit opt-in (only with documented customer consent)")
async def opt_in(customer_id: uuid.UUID, session: SessionDep, settings: SettingsDep, user: StaffDep,
                 body: ConsentChange | None = None) -> Customer:
    body = body or ConsentChange()
    customer = await _get(session, customer_id)
    record_audit(session, actor_id=user.id, action="customer.opt_in", entity_type="customer",
                 entity_id=customer.id, details={"source": body.source, "note": body.note})
    return await ConversationManager(session, settings).set_consent(customer, ConsentStatus.OPTED_IN, body.source)
