"""Rate-limited campaign sender (runs inside the worker when CAMPAIGNS_ENABLED=true)."""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import or_, select

from app.core import metrics
from app.core.constants import CampaignRecipientStatus as RS
from app.core.constants import CampaignStatus as CS
from app.core.constants import SenderType, TemplateCategory
from app.core.exceptions import PolicyViolationError
from app.core.logging import get_logger
from app.models import Campaign, CampaignRecipient, Customer
from app.models.base import utcnow
from app.repositories.conversations import ConversationRepository
from app.services.campaigns import eligibility
from app.services.container import ServiceContainer
from app.services.whatsapp.messaging import MessagingService, OutboundRequest

logger = get_logger(__name__)
BATCH_SIZE = 50


class CampaignSender:
    def __init__(self, container: ServiceContainer) -> None:
        self.container = container

    async def tick(self, stop: asyncio.Event | None = None) -> int:
        """Send one batch for each running campaign. Returns messages attempted."""
        if not self.container.settings.campaigns_enabled:
            return 0
        attempted = 0
        async with self.container.session_factory() as session:
            now = utcnow()
            campaign_ids = (await session.execute(
                select(Campaign.id).where(Campaign.status == CS.RUNNING.value,
                                          or_(Campaign.scheduled_at.is_(None), Campaign.scheduled_at <= now))
            )).scalars().all()
        for campaign_id in campaign_ids:
            attempted += await self._run_batch(campaign_id, stop)
        return attempted

    async def _run_batch(self, campaign_id: uuid.UUID, stop: asyncio.Event | None) -> int:
        settings = self.container.settings
        sent = 0
        async with self.container.session_factory() as session:
            recipients = (await session.execute(
                select(CampaignRecipient).where(CampaignRecipient.campaign_id == campaign_id,
                                                CampaignRecipient.status == RS.PENDING.value).limit(BATCH_SIZE)
            )).scalars().all()
            if not recipients:
                campaign = await session.get(Campaign, campaign_id)
                if campaign and campaign.status == CS.RUNNING.value:
                    campaign.status, campaign.completed_at = CS.COMPLETED.value, utcnow()
                    await session.commit()
                    logger.info("campaign_completed", extra={"campaign_id": str(campaign_id)})
                return 0
            messaging = MessagingService(session, self.container.whatsapp, settings)
            conversations = ConversationRepository(session)
            for recipient in recipients:
                if stop is not None and stop.is_set():
                    break
                campaign = await session.get(Campaign, campaign_id, populate_existing=True)
                if campaign is None or campaign.status != CS.RUNNING.value:
                    break  # paused/cancelled mid-batch
                customer = await session.get(Customer, recipient.customer_id)
                status = eligibility(customer) if customer else RS.SKIPPED_NO_CONSENT
                if status != RS.PENDING or customer is None:
                    recipient.status = status.value  # consent re-checked at send time
                    await session.commit()
                    continue
                conversation, _ = await conversations.get_or_create_open(customer.id, settings.meta_phone_number_id)
                try:
                    outcome = await messaging.deliver(conversation, customer, OutboundRequest(
                        kind="template", template_name=campaign.template_name,
                        template_language=campaign.template_language,
                        template_components=list(campaign.template_components or []),
                        template_category=campaign.category,
                        idempotency_key=f"campaign:{campaign.id}:{customer.id}", sender_type=SenderType.SYSTEM,
                        marketing=campaign.category == TemplateCategory.MARKETING.value,
                    ))
                except PolicyViolationError as exc:
                    recipient.status, recipient.error = RS.FAILED.value, exc.code
                    await session.commit()
                    continue
                if outcome.sent and outcome.message is not None:
                    recipient.status, recipient.sent_at = RS.SENT.value, utcnow()
                    recipient.meta_message_id = outcome.message.meta_message_id
                elif outcome.reason != "duplicate":
                    recipient.status, recipient.error = RS.FAILED.value, outcome.reason
                else:
                    recipient.status = RS.SENT.value
                await session.commit()
                sent += 1
                metrics.inc("campaign_messages", {"status": recipient.status})
                await asyncio.sleep(settings.campaign_send_interval_seconds)
        return sent
