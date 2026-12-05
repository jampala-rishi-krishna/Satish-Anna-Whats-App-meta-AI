"""Lead capture from AI decisions and staff edits."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import INTENT_SERVICE_INTEREST, LEAD_INTENTS, LeadStatus
from app.models import Branch, Conversation, Lead
from app.repositories.leads import LeadRepository
from app.schemas.ai import IntentDecision, LeadScoreDecision


class LeadService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = LeadRepository(session)

    async def detect_branch(self, text: str | None) -> Branch | None:
        if not text:
            return None
        lowered = text.lower()
        branches = (await self.session.execute(select(Branch).where(Branch.active.is_(True)))).scalars().all()
        for branch in branches:
            keys = {branch.branch_name.lower(), (branch.city or "").lower()}
            keys |= {part.strip().lower() for part in branch.branch_name.split(",")}
            if "dilsukhnagar" in branch.branch_name.lower():
                keys |= {"dilsukhnagar", "dsnr", "dilshuknagar", "hyderabad", "hyd"}
            if "khammam" in branch.branch_name.lower():
                keys |= {"khammam", "kmm"}
            if any(k and k in lowered for k in keys):
                return branch
        return None

    async def capture_from_ai(
        self,
        conversation: Conversation,
        intent: IntentDecision,
        score: LeadScoreDecision,
        text: str | None,
        min_score: int = 20,
    ) -> Lead | None:
        """Create/update the conversation's lead. Never sets budget (not inferred)."""
        existing = await self.repo.get_by_conversation(conversation.id)
        if existing is None and (intent.intent not in LEAD_INTENTS or score.score < min_score):
            return None
        branch = await self.detect_branch(text)
        if branch and conversation.branch_id is None:
            conversation.branch_id = branch.id
        interest = INTENT_SERVICE_INTEREST.get(intent.intent)
        if existing is None:
            lead = Lead(
                customer_id=conversation.customer_id,
                conversation_id=conversation.id,
                service_interest=interest,
                preferred_branch_id=branch.id if branch else None,
                purchase_intent=score.purchase_intent,
                lead_score=score.score,
                lead_status=LeadStatus.NEW.value,
                source="WHATSAPP_AI",
            )
            self.session.add(lead)
            return lead
        # Update: keep the highest score seen; fill gaps without overwriting staff edits.
        existing.lead_score = max(existing.lead_score or 0, score.score)
        if score.purchase_intent == "HIGH" or not existing.purchase_intent:
            existing.purchase_intent = score.purchase_intent
        if interest and not existing.service_interest:
            existing.service_interest = interest
        if branch and not existing.preferred_branch_id:
            existing.preferred_branch_id = branch.id
        return existing
