"""Campaign compliance rules.

Bulk messaging is OFF by default (CAMPAIGNS_ENABLED=false) and requires:
  * an authenticated ADMIN to approve and to start,
  * a Meta template that is APPROVED and whose category matches the campaign,
  * recipients with explicit opt-in consent who have not opted out (re-checked at send time),
  * audit logs for create / approve / start / pause,
  * a send rate limit (CAMPAIGN_SEND_INTERVAL_SECONDS) and per-recipient delivery tracking.
No model output can create, approve or start a campaign.
"""

from __future__ import annotations

import uuid
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.constants import CampaignRecipientStatus as RS
from app.core.constants import CampaignStatus as CS
from app.core.constants import ConsentStatus
from app.core.exceptions import ConflictError, NotFoundError, PolicyViolationError
from app.models import Campaign, CampaignRecipient, Customer
from app.models.base import utcnow
from app.schemas.campaign import CampaignCreate
from app.services.audit import record_audit
from app.services.whatsapp.client import WhatsAppClient
from app.services.whatsapp.templates import validate_template


def eligibility(customer: Customer) -> RS:
    if customer.consent_status == ConsentStatus.OPTED_OUT.value or customer.opt_out_timestamp is not None:
        return RS.SKIPPED_OPT_OUT
    if customer.consent_status != ConsentStatus.OPTED_IN.value:
        return RS.SKIPPED_NO_CONSENT
    return RS.PENDING


class CampaignService:
    def __init__(self, session: AsyncSession, settings: Settings, whatsapp: WhatsAppClient) -> None:
        self.session = session
        self.settings = settings
        self.whatsapp = whatsapp

    async def get(self, campaign_id: uuid.UUID) -> Campaign:
        campaign = await self.session.get(Campaign, campaign_id)
        if campaign is None:
            raise NotFoundError("Campaign not found")
        return campaign

    async def recipient_counts(self, campaign_id: uuid.UUID) -> dict[str, int]:
        rows = await self.session.execute(
            select(CampaignRecipient.status, func.count()).where(CampaignRecipient.campaign_id == campaign_id)
            .group_by(CampaignRecipient.status)
        )
        return {status: int(count) for status, count in rows.all()}

    async def create(self, data: CampaignCreate, actor_id: uuid.UUID) -> tuple[Campaign, int, dict[str, int]]:
        ids = list(dict.fromkeys(data.customer_ids))
        customers = (await self.session.execute(select(Customer).where(Customer.id.in_(ids)))).scalars().all()
        if len(customers) != len(ids):
            raise PolicyViolationError("Some customer_ids do not exist", code="unknown_customers")
        statuses = {c.id: eligibility(c) for c in customers}
        counts = Counter(s.value for s in statuses.values())
        eligible = counts.get(RS.PENDING.value, 0)
        if eligible == 0:
            raise PolicyViolationError("No recipients have opt-in consent; campaign blocked", code="no_eligible_recipients")
        campaign = Campaign(
            name=data.name, template_name=data.template_name, template_language=data.template_language,
            template_components=data.template_components, category=data.category.value, status=CS.DRAFT.value,
            created_by=actor_id, scheduled_at=data.scheduled_at, notes=data.notes,
        )
        self.session.add(campaign)
        await self.session.flush()
        self.session.add_all(
            CampaignRecipient(campaign_id=campaign.id, customer_id=cid, status=st.value) for cid, st in statuses.items()
        )
        record_audit(self.session, actor_id=actor_id, action="campaign.create", entity_type="campaign",
                     entity_id=campaign.id, details={"recipients": len(ids), "eligible": eligible,
                                                     "template": data.template_name, "category": data.category.value})
        await self.session.commit()
        excluded = {k: v for k, v in counts.items() if k != RS.PENDING.value}
        return campaign, eligible, excluded

    async def approve(self, campaign_id: uuid.UUID, actor_id: uuid.UUID) -> Campaign:
        campaign = await self.get(campaign_id)
        if campaign.status != CS.DRAFT.value:
            raise ConflictError(f"Only DRAFT campaigns can be approved (status={campaign.status})")
        await validate_template(self.whatsapp, campaign.template_name, campaign.template_language, campaign.category)
        campaign.status, campaign.approved_by, campaign.approved_at = CS.APPROVED.value, actor_id, utcnow()
        record_audit(self.session, actor_id=actor_id, action="campaign.approve", entity_type="campaign",
                     entity_id=campaign.id)
        await self.session.commit()
        return campaign

    async def start(self, campaign_id: uuid.UUID, actor_id: uuid.UUID) -> Campaign:
        if not self.settings.campaigns_enabled:
            raise PolicyViolationError("Campaign sending is disabled (CAMPAIGNS_ENABLED=false)",
                                       code="campaigns_disabled")
        campaign = await self.get(campaign_id)
        if campaign.status not in (CS.APPROVED.value, CS.PAUSED.value) or campaign.approved_at is None:
            raise ConflictError(f"Campaign must be APPROVED or PAUSED to start (status={campaign.status})")
        campaign.status = CS.RUNNING.value
        campaign.started_at = campaign.started_at or utcnow()
        record_audit(self.session, actor_id=actor_id, action="campaign.start", entity_type="campaign",
                     entity_id=campaign.id)
        await self.session.commit()
        return campaign

    async def pause(self, campaign_id: uuid.UUID, actor_id: uuid.UUID) -> Campaign:
        campaign = await self.get(campaign_id)
        if campaign.status != CS.RUNNING.value:
            raise ConflictError(f"Only RUNNING campaigns can be paused (status={campaign.status})")
        campaign.status = CS.PAUSED.value
        record_audit(self.session, actor_id=actor_id, action="campaign.pause", entity_type="campaign",
                     entity_id=campaign.id)
        await self.session.commit()
        return campaign
