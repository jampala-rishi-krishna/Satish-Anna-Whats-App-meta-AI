"""Campaigns: staff may draft; only ADMINs approve/start/pause. Disabled by default."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from app.api.deps import AdminDep, ContainerDep, SessionDep, StaffDep
from app.models import Campaign
from app.schemas.campaign import CampaignCreate, CampaignCreateResponse, CampaignDetail, CampaignRead
from app.services.campaigns import CampaignService
from app.utils.pagination import Page, PageParams, page_params, paginate

router = APIRouter(prefix="/campaigns", tags=["campaigns"])
PageDep = Annotated[PageParams, Depends(page_params)]


def _svc(session: SessionDep, container: ContainerDep) -> CampaignService:
    return CampaignService(session, container.settings, container.whatsapp)


SvcDep = Annotated[CampaignService, Depends(_svc)]


@router.get("", response_model=Page[CampaignRead])
async def list_campaigns(session: SessionDep, _: StaffDep, params: PageDep) -> dict[str, Any]:
    items, total = await paginate(session, select(Campaign).order_by(Campaign.created_at.desc()), params)
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size}


@router.post("", response_model=CampaignCreateResponse, status_code=status.HTTP_201_CREATED,
             summary="Draft a campaign (recipients must have opt-in consent)")
async def create_campaign(body: CampaignCreate, user: StaffDep, svc: SvcDep) -> dict[str, Any]:
    campaign, eligible, excluded = await svc.create(body, user.id)
    return {**CampaignRead.model_validate(campaign).model_dump(), "eligible_recipients": eligible,
            "excluded_recipients": excluded}


@router.get("/{campaign_id}", response_model=CampaignDetail)
async def get_campaign(campaign_id: uuid.UUID, _: StaffDep, svc: SvcDep) -> dict[str, Any]:
    campaign = await svc.get(campaign_id)
    return {**CampaignRead.model_validate(campaign).model_dump(),
            "recipient_counts": await svc.recipient_counts(campaign_id)}


@router.post("/{campaign_id}/approve", response_model=CampaignRead, summary="Admin approval (validates template)")
async def approve_campaign(campaign_id: uuid.UUID, user: AdminDep, svc: SvcDep) -> Campaign:
    return await svc.approve(campaign_id, user.id)


@router.post("/{campaign_id}/start", response_model=CampaignRead, summary="Start sending (requires CAMPAIGNS_ENABLED)")
async def start_campaign(campaign_id: uuid.UUID, user: AdminDep, svc: SvcDep) -> Campaign:
    return await svc.start(campaign_id, user.id)


@router.post("/{campaign_id}/pause", response_model=CampaignRead)
async def pause_campaign(campaign_id: uuid.UUID, user: AdminDep, svc: SvcDep) -> Campaign:
    return await svc.pause(campaign_id, user.id)
