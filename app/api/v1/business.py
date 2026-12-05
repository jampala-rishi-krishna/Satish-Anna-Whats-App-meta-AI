"""Business, branch and service catalogue (read for staff, verification edits for admins)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import AdminDep, SessionDep, StaffDep
from app.core.exceptions import NotFoundError
from app.models import Branch, Business, ProductService
from app.schemas.business import BranchRead, BranchUpdate, BusinessRead, ServiceRead, ServiceUpdate
from app.services.audit import record_audit
from app.services.business.service_catalog import ServiceCatalog

router = APIRouter(tags=["business"])


@router.get("/business", response_model=BusinessRead)
async def get_business(session: SessionDep, _: StaffDep) -> Business:
    business = await session.scalar(select(Business).limit(1))
    if business is None:
        raise NotFoundError("Business not seeded; run scripts/seed_business.py")
    return business


@router.get("/branches", response_model=list[BranchRead])
async def list_branches(session: SessionDep, _: StaffDep) -> list[Branch]:
    return list((await session.execute(select(Branch).order_by(Branch.branch_name))).scalars().all())


@router.patch("/branches/{branch_id}", response_model=BranchRead,
              summary="Correct/verify branch facts (admin). VERIFIED_* lets the AI state them.")
async def update_branch(branch_id: uuid.UUID, body: BranchUpdate, session: SessionDep, user: AdminDep) -> Branch:
    branch = await session.get(Branch, branch_id)
    if branch is None:
        raise NotFoundError("Branch not found")
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(branch, key, value.value if hasattr(value, "value") else value)
    record_audit(session, actor_id=user.id, action="branch.update", entity_type="branch", entity_id=branch.id,
                 details={"fields": sorted(changes)})
    await session.commit()
    return branch


@router.get("/services", response_model=list[ServiceRead])
async def list_services(session: SessionDep, _: StaffDep) -> list[ProductService]:
    return await ServiceCatalog(session).active()


@router.patch("/services/{service_id}", response_model=ServiceRead,
              summary="Update service facts (admin). Prices are quoted only if pricing_verified=true.")
async def update_service(service_id: uuid.UUID, body: ServiceUpdate, session: SessionDep,
                         user: AdminDep) -> ProductService:
    service = await session.get(ProductService, service_id)
    if service is None:
        raise NotFoundError("Service not found")
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(service, key, value.value if hasattr(value, "value") else value)
    record_audit(session, actor_id=user.id, action="service.update", entity_type="service", entity_id=service.id,
                 details={"fields": sorted(changes)})
    await session.commit()
    return service
