"""Automation-mode state machine with row locking and an audit trail.

Transitions (anything else -> 409 Conflict):
    TAKEOVER            AI_ACTIVE | PAUSED            -> HUMAN_ACTIVE
    AUTO_ESCALATION     AI_ACTIVE                     -> HUMAN_ACTIVE
    BUSINESS_APP_REPLY  AI_ACTIVE                     -> HUMAN_ACTIVE
    RELEASE             HUMAN_ACTIVE | PAUSED         -> AI_ACTIVE
    AUTO_RELEASE        HUMAN_ACTIVE                  -> AI_ACTIVE
    PAUSE               AI_ACTIVE | HUMAN_ACTIVE      -> PAUSED
    RESUME              PAUSED                        -> AI_ACTIVE
    CLOSE               any non-CLOSED                -> CLOSED (status CLOSED)
Requesting the mode the conversation is already in is an idempotent no-op.
Staff actions require a staff identity; system actions (auto-escalation, Coexistence echo,
timeout auto-release) are logged with staff_id NULL and a reason. System takeovers raise a
staff notification. taken_over_at / taken_over_by / released_at are kept on the conversation.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import metrics
from app.core.constants import AutomationMode as M
from app.core.constants import ConversationStatus
from app.core.constants import TakeoverAction as A
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.logging import get_logger
from app.models import Conversation, HumanTakeoverLog
from app.models.base import utcnow
from app.models.notification import NotificationType
from app.repositories.conversations import ConversationRepository
from app.services.notifications import NotificationService

logger = get_logger(__name__)

TRANSITIONS: dict[A, tuple[set[M], M]] = {
    A.TAKEOVER: ({M.AI_ACTIVE, M.PAUSED}, M.HUMAN_ACTIVE),
    A.AUTO_ESCALATION: ({M.AI_ACTIVE}, M.HUMAN_ACTIVE),
    A.BUSINESS_APP_REPLY: ({M.AI_ACTIVE}, M.HUMAN_ACTIVE),
    A.RELEASE: ({M.HUMAN_ACTIVE, M.PAUSED}, M.AI_ACTIVE),
    A.AUTO_RELEASE: ({M.HUMAN_ACTIVE}, M.AI_ACTIVE),
    A.PAUSE: ({M.AI_ACTIVE, M.HUMAN_ACTIVE}, M.PAUSED),
    A.RESUME: ({M.PAUSED}, M.AI_ACTIVE),
    A.CLOSE: ({M.AI_ACTIVE, M.HUMAN_ACTIVE, M.PAUSED}, M.CLOSED),
}


# Actions that change who answers the customer must come from an authenticated staff member.
STAFF_ACTIONS = {A.TAKEOVER, A.RELEASE, A.PAUSE, A.RESUME, A.CLOSE}
# System-initiated actions (no staff identity). AUTO_RELEASE is only used by the configured
# timeout policy (HUMAN_TAKEOVER_AUTO_RELEASE_MINUTES > 0); nothing else returns control to AI.
SYSTEM_ACTIONS = {A.AUTO_ESCALATION, A.BUSINESS_APP_REPLY, A.AUTO_RELEASE}


def _notification_for(action: A, reason: str | None) -> NotificationType | None:
    """Which staff alert a system takeover should raise (staff takeovers raise none)."""
    text = (reason or "").lower()
    if action == A.BUSINESS_APP_REPLY:
        return NotificationType.BUSINESS_APP_TAKEOVER
    if action == A.AUTO_ESCALATION:
        if "human_request" in text:
            return NotificationType.HUMAN_REQUESTED
        if "medical_suitability" in text:
            return NotificationType.MEDICAL_SUITABILITY
        return NotificationType.AUTO_ESCALATED
    return None


class HumanHandoffService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ConversationRepository(session)

    async def apply(
        self,
        conversation_id: uuid.UUID,
        action: A,
        *,
        staff_id: uuid.UUID | None = None,
        reason: str | None = None,
        assign: bool = False,
        commit: bool = True,
    ) -> Conversation:
        if action in STAFF_ACTIONS and staff_id is None:
            raise ForbiddenError(f"{action.value} requires an authenticated staff member",
                                 code="staff_identity_required")
        if action in SYSTEM_ACTIONS:
            staff_id = None  # system actions are never attributed to a person
        conversation = await self.repo.get_for_update(conversation_id)
        if conversation is None:
            raise NotFoundError("Conversation not found")
        allowed_from, target = TRANSITIONS[action]
        current = M(conversation.automation_mode)
        if current == target:
            return conversation
        if current not in allowed_from:
            raise ConflictError(f"Cannot {action.value.lower()} a conversation in mode {current.value}",
                                code="invalid_transition")
        now = utcnow()
        conversation.automation_mode = target.value
        conversation.mode_changed_at = now
        if target == M.CLOSED:
            conversation.status = ConversationStatus.CLOSED.value
        if target == M.HUMAN_ACTIVE:
            conversation.needs_attention = True
            conversation.taken_over_at = now
            conversation.taken_over_by = staff_id
            conversation.released_at = None
            if action == A.TAKEOVER and assign and staff_id:
                conversation.assigned_staff_id = staff_id
        if current == M.HUMAN_ACTIVE and target != M.HUMAN_ACTIVE:
            conversation.released_at = now
        if action in (A.RELEASE, A.RESUME, A.CLOSE):
            conversation.needs_attention = False
        self.session.add(HumanTakeoverLog(
            conversation_id=conversation.id, staff_id=staff_id, action=action.value,
            previous_mode=current.value, new_mode=target.value,
            reason=(reason or ("system" if action in SYSTEM_ACTIONS else ""))[:1000] or None,
        ))
        notification = _notification_for(action, reason)
        if notification is not None:
            await NotificationService(self.session).notify(
                notification, conversation, details={"action": action.value, "reason": (reason or "")[:300]})
        if commit:
            await self.session.commit()
        metrics.inc("handoff", {"action": action.value})
        logger.info("automation_mode_changed", extra={
            "conversation_id": str(conversation.id), "action": action.value,
            "from": current.value, "to": target.value, "staff_id": str(staff_id) if staff_id else None})
        return conversation
