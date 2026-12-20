"""Central AI orchestration for inbound WhatsApp messages.

Flow for each inbound message event (see ARCHITECTURE.md):
  1. normalise + persist inbound message (dedup on WhatsApp message id)
  2. resolve customer / open conversation, update 24h service window
  3. handle STOP / START consent keywords (deterministic, no AI)
  4. check automation mode (HUMAN_ACTIVE / PAUSED / CLOSED => no AI reply)
  5. decisions (Jev: intent, lead score, escalation, safety; deterministic fallback)
  6. deterministic business rules (suppress / escalate / lead capture)
  7. retrieve knowledge (RAG), build prompt from the versioned template
  8. generate with the LLM (NVIDIA Mistral / Groq / mock), validate against verified facts
  9. send via Meta with an idempotency key, re-checking automation mode under a row lock
 10. store decision trace (AIInteractionLog) and update conversation state
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import metrics
from app.core.config import Settings
from app.core.constants import (
    OPT_IN_KEYWORDS,
    OPT_OUT_KEYWORDS,
    AutomationMode,
    ConsentStatus,
    DeliveryStatus,
    Intent,
    MessageDirection,
    SenderType,
    TakeoverAction,
)
from app.core.exceptions import ConflictError, NotFoundError, ProviderError
from app.core.logging import get_logger
from app.models import AIInteractionLog, Conversation, Customer, Message
from app.repositories.messages import MessageRepository
from app.schemas.ai import DecisionBundle, OrchestrationResult
from app.services.ai.decision_engine import DecisionEngine
from app.services.ai.groq_client import LLMProvider
from app.services.ai.prompt_builder import build_messages, history_messages, load_prompt
from app.services.ai.response_validator import (
    fallback_kind_for_intent,
    location_fallback,
    safe_message,
    shorten_for_whatsapp,
    validate_reply,
)
from app.services.ai.settings_store import RuntimeSettings, load_runtime_settings
from app.services.business.branch_service import BranchService
from app.services.business.lead_service import LeadService
from app.services.business.service_catalog import ServiceCatalog
from app.services.conversations.human_handoff import HumanHandoffService
from app.services.conversations.manager import ConversationManager
from app.services.knowledge.embeddings import EmbeddingProvider
from app.services.knowledge.retrieval import RetrievalService
from app.services.privacy.pii import mask_pii
from app.services.whatsapp.client import WhatsAppClient
from app.services.whatsapp.messaging import MessagingService, OutboundRequest
from app.services.whatsapp.webhook_parser import extract_inbound
from app.utils.idempotency import reply_key
from app.utils.language import DEFAULT_LANGUAGE, detect_language

logger = get_logger(__name__)


@dataclass(slots=True)
class ComposedReply:
    text: str
    used_fallback: bool
    issues: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    model: str | None = None
    latency_ms: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    error_code: str | None = None
    retrieval_top_score: float | None = None
    provider_attempts: int = 0
    provider_waited: float = 0.0


class AIOrchestrator:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        llm: LLMProvider,
        decision_engine: DecisionEngine,
        whatsapp: WhatsAppClient,
        embedder: EmbeddingProvider,
    ) -> None:
        self.session = session
        self.settings = settings
        self.llm = llm
        self.engine = decision_engine
        self.whatsapp = whatsapp
        self.embedder = embedder
        self.manager = ConversationManager(session, settings)
        self.messaging = MessagingService(session, whatsapp, settings)
        self.messages = MessageRepository(session)
        self.prompt = load_prompt(settings.prompt_file)

    # ------------------------------------------------------------------ logging helpers
    async def _log(self, *, conversation_id: uuid.UUID | None, message_id: uuid.UUID | None, provider: str,
                   operation: str, model: str | None = None, intent: str | None = None,
                   decision: dict[str, Any] | None = None, confidence: float | None = None,
                   summary: str | None = None, latency_ms: int | None = None, success: bool = True,
                   error_code: str | None = None, input_tokens: int | None = None,
                   output_tokens: int | None = None) -> AIInteractionLog:
        entry = AIInteractionLog(
            conversation_id=conversation_id, message_id=message_id, provider=provider, model=model,
            operation=operation, intent=intent, decision_json=decision or {}, confidence=confidence,
            prompt_version=self.prompt.version, response_summary=(summary or "")[:300] or None,
            latency_ms=latency_ms, success=success, error_code=error_code,
            input_tokens=input_tokens, output_tokens=output_tokens,
        )
        self.session.add(entry)
        return entry

    # ------------------------------------------------------------------ reply composition
    async def compose_reply(self, *, text: str, language: str, decisions: DecisionBundle,
                            history: list[dict[str, str]], extra_guidance: list[str] | None = None,
                            customer_name: str | None = None) -> ComposedReply:
        retrieval = RetrievalService(self.session, self.embedder)
        # Privacy: only a PII-masked query may reach an external embedding provider.
        query = mask_pii(text, known_names=(customer_name,) if customer_name else ()).text
        knowledge = await retrieval.search(
            query, top_k=self.settings.retrieval_top_k, min_score=self.settings.retrieval_min_score
        )
        facts = await BranchService(self.session).facts()
        prices = await ServiceCatalog(self.session).price_facts()
        messages = build_messages(
            template=self.prompt, language=language, decisions=decisions, facts=facts, prices=prices,
            knowledge=knowledge, history=history, user_text=text, extra_guidance=extra_guidance,
            customer_name=customer_name,
        )
        fallback_text = safe_message(fallback_kind_for_intent(decisions.intent.intent), language)
        if decisions.intent.intent == Intent.LOCATION_ENQUIRY and facts.branch_summaries:
            fallback_text = location_fallback(language, facts.branch_summaries, text)
        composed = ComposedReply(
            text=fallback_text, used_fallback=True, sources=[k.title for k in knowledge],
            retrieval_top_score=knowledge[0].score if knowledge else None,
        )
        start = time.perf_counter()
        try:
            generated = await self.llm.generate_reply(messages)
        except ProviderError as exc:
            composed.error_code = exc.code or "provider_error"
            composed.provider_attempts = getattr(exc, "attempts", 0)
            composed.provider_waited = getattr(exc, "waited_seconds", 0.0)
            composed.latency_ms = int((time.perf_counter() - start) * 1000)
            metrics.inc("llm_fallback", {"reason": composed.error_code})
            logger.warning("llm_unavailable_fallback", extra={"code": composed.error_code})
            return composed
        composed.model, composed.latency_ms = generated.model, generated.latency_ms
        composed.input_tokens, composed.output_tokens = generated.input_tokens, generated.output_tokens
        medical = decisions.intent.intent == Intent.CHEMOTHERAPY_WIG_ENQUIRY or decisions.safety.medical >= 0.6
        result = validate_reply(generated.text, facts, prices, medical_context=medical)
        composed.issues = result.issues
        if result.ok:
            composed.text, composed.used_fallback = result.text, False
        elif self.settings.always_reply and result.text:
            # Always-reply mode: keep the AI's own answer (WhatsApp clean-up only); log the issues.
            composed.text, composed.used_fallback = shorten_for_whatsapp(result.text), False
            logger.info("validator_issues_ignored", extra={"issues": result.issues})
        else:
            metrics.inc("reply_blocked", {"reason": result.issues[0]})
            logger.warning("reply_blocked_by_validator", extra={"issues": result.issues})
        return composed

    # ------------------------------------------------------------------ main entry point
    async def handle_message_event(self, payload: dict[str, Any], event_id: uuid.UUID | None) -> OrchestrationResult:
        inbound = extract_inbound(payload)
        ctx = await self.manager.record_inbound(inbound, event_id)
        conversation, customer, message = ctx.conversation, ctx.customer, ctx.message
        key = reply_key(inbound.message_id)

        if not ctx.created and await self.messages.get_by_idempotency_key(key):
            metrics.inc("orchestrator", {"action": "skipped_duplicate"})
            return OrchestrationResult(action="skipped_duplicate")

        if self.settings.mark_inbound_as_read:
            await self.whatsapp.mark_message_as_read(inbound.message_id)

        language = customer.preferred_language or detect_language(inbound.text)  # set per message by manager
        normalized = (inbound.text or "").strip().lower().rstrip(".!")

        # Consent keywords are handled deterministically, independent of AI mode.
        if normalized in OPT_OUT_KEYWORDS or normalized in OPT_IN_KEYWORDS:
            return await self._handle_consent(conversation, customer, normalized in OPT_OUT_KEYWORDS, language, key,
                                              event_id)

        rs = await load_runtime_settings(self.session, self.settings)
        conversation = await self.manager.maybe_auto_release(conversation, rs.human_takeover_auto_release_minutes)
        return await self.respond(conversation=conversation, customer=customer, message=message, text=inbound.text,
                                  language=language, idempotency_key=key, event_id=event_id, rs=rs,
                                  message_type=inbound.message_type)

    async def respond(self, *, conversation: Conversation, customer: Customer, message: Message, text: str | None,
                      language: str, idempotency_key: str, event_id: uuid.UUID | None, rs: RuntimeSettings,
                      message_type: str = "text") -> OrchestrationResult:
        mode = AutomationMode(conversation.automation_mode)
        always = self.settings.always_reply
        staff_pause = mode == AutomationMode.HUMAN_ACTIVE and rs.takeover_on_business_app_reply
        if always and mode != AutomationMode.AI_ACTIVE and not staff_pause:
            # Always-reply mode: no escalation pause; put the conversation back on AI.
            # Exception (Coexistence): when staff reply from the WhatsApp Business app and
            # TAKEOVER_ON_BUSINESS_APP_REPLY is on, the AI stays quiet in that chat until
            # HUMAN_TAKEOVER_AUTO_RELEASE_MINUTES pass without staff activity.
            conversation.automation_mode = AutomationMode.AI_ACTIVE.value
            await self.session.commit()
            mode = AutomationMode.AI_ACTIVE
        if mode != AutomationMode.AI_ACTIVE:
            # Human takeover / paused / closed: never auto-reply. Flag for staff instead.
            conversation.needs_attention = True
            await self.session.commit()
            metrics.inc("orchestrator", {"action": f"skipped_{mode.value.lower()}"})
            return OrchestrationResult(action=f"skipped_{mode.value.lower()}", prompt_version=self.prompt.version)
        if not rs.ai_auto_reply_enabled:
            conversation.needs_attention = True
            await self.session.commit()
            return OrchestrationResult(action="skipped_auto_reply_disabled")

        if not text:
            conversation.needs_attention = True
            outcome = await self.messaging.deliver(conversation, customer, OutboundRequest(
                kind="text", text=safe_message("non_text", language), idempotency_key=idempotency_key,
                sender_type=SenderType.AI, is_ai_generated=True, source_event_id=event_id,
                require_mode=AutomationMode.AI_ACTIVE,
            ))
            return OrchestrationResult(action=f"non_text_{outcome.reason}", reply_text=safe_message("non_text", language),
                                       outbound_message_id=outcome.message.id if outcome.message else None)

        history_rows = await self.messages.recent_history(conversation.id, self.settings.history_message_limit)
        earlier_customer = [m.text_content for m in history_rows
                            if m.direction == MessageDirection.INBOUND.value and m.id != message.id and m.text_content]
        decisions = await self.engine.decide(
            text, earlier_customer, rs, known_names=(customer.customer_name,) if customer.customer_name else ())
        await self._log(
            conversation_id=conversation.id, message_id=message.id, provider=decisions.provider,
            operation="decide", model=self.settings.jev_model if decisions.provider == "jev" else None,
            intent=decisions.intent.intent.value, confidence=decisions.intent.confidence,
            decision={"intent": decisions.intent.model_dump(mode="json"), "lead": decisions.lead.model_dump(),
                      "escalation": decisions.escalation.model_dump(), "safety": decisions.safety.model_dump()},
            latency_ms=decisions.latency_ms, success=decisions.error in (None, "jev_not_configured"),
            error_code=decisions.error,
        )
        conversation.intent = decisions.intent.intent.value
        conversation.lead_score = max(conversation.lead_score or 0, decisions.lead.score)
        if decisions.escalation.needs_attention:
            conversation.needs_attention = True
        await LeadService(self.session).capture_from_ai(conversation, decisions.intent, decisions.lead, text)
        await self.session.commit()

        if decisions.escalation.suppress_reply and not always:
            conversation.needs_attention = True
            await self.session.commit()
            metrics.inc("orchestrator", {"action": "suppressed"})
            return OrchestrationResult(action="suppressed", decisions=decisions)

        if decisions.escalation.escalate and not always:
            return await self._escalate(conversation, customer, message, decisions, language, idempotency_key, event_id)

        composed = await self.compose_reply(text=text, language=language, decisions=decisions,
                                            history=history_messages(history_rows),
                                            customer_name=customer.customer_name)
        log = await self._log(
            conversation_id=conversation.id, message_id=message.id, provider=self.llm.name, model=composed.model,
            operation="generate_reply", intent=decisions.intent.intent.value,
            decision={"validation_issues": composed.issues, "used_fallback": composed.used_fallback,
                      "knowledge_sources": composed.sources, "retrieval_top_score": composed.retrieval_top_score,
                      "provider_attempts": composed.provider_attempts,
                      "provider_waited_seconds": composed.provider_waited},
            summary=composed.text, latency_ms=composed.latency_ms, success=composed.error_code is None,
            error_code=composed.error_code or ("validator_blocked" if composed.issues and composed.used_fallback
                                               else None),
            input_tokens=composed.input_tokens, output_tokens=composed.output_tokens,
        )
        await self.session.commit()

        outcome = await self.messaging.deliver(conversation, customer, OutboundRequest(
            kind="text", text=composed.text, idempotency_key=idempotency_key, sender_type=SenderType.AI,
            is_ai_generated=True, source_event_id=event_id, require_mode=AutomationMode.AI_ACTIVE,
        ))
        if outcome.message is not None:
            log.message_id = message.id
            await self.session.commit()
        action = "replied" if outcome.sent else f"not_sent_{outcome.reason}"
        metrics.inc("orchestrator", {"action": action})
        return OrchestrationResult(
            action=action, reply_text=composed.text, decisions=decisions, validation_issues=composed.issues,
            outbound_message_id=outcome.message.id if outcome.message else None,
            knowledge_sources=composed.sources, prompt_version=self.prompt.version,
        )

    async def _escalate(self, conversation: Conversation, customer: Customer, message: Message,
                        decisions: DecisionBundle, language: str, key: str,
                        event_id: uuid.UUID | None) -> OrchestrationResult:
        kind = "medical_handoff" if "medical_suitability" in decisions.escalation.reasons else "handoff"
        text = safe_message(kind, language)
        outcome = await self.messaging.deliver(conversation, customer, OutboundRequest(
            kind="text", text=text, idempotency_key=key, sender_type=SenderType.AI, is_ai_generated=True,
            source_event_id=event_id, require_mode=AutomationMode.AI_ACTIVE,
        ))
        try:
            await HumanHandoffService(self.session).apply(
                conversation.id, TakeoverAction.AUTO_ESCALATION,
                reason="Auto-escalation: " + ", ".join(decisions.escalation.reasons),
            )
        except ConflictError:
            pass  # already human/paused: nothing to do
        metrics.inc("orchestrator", {"action": "escalated"})
        return OrchestrationResult(action="escalated", reply_text=text, decisions=decisions,
                                   outbound_message_id=outcome.message.id if outcome.message else None,
                                   prompt_version=self.prompt.version)

    async def _handle_consent(self, conversation: Conversation, customer: Customer, opt_out: bool, language: str,
                              key: str, event_id: uuid.UUID | None) -> OrchestrationResult:
        status = ConsentStatus.OPTED_OUT if opt_out else ConsentStatus.OPTED_IN
        await self.manager.set_consent(customer, status, "whatsapp_keyword")
        text = safe_message("opt_out" if opt_out else "opt_in", language)
        # Confirmation is a direct service response to the customer's own message (window is open).
        outcome = await self.messaging.deliver(conversation, customer, OutboundRequest(
            kind="text", text=text, idempotency_key=key, sender_type=SenderType.SYSTEM, source_event_id=event_id,
        ))
        metrics.inc("consent_change", {"status": status.value})
        return OrchestrationResult(action="opted_out" if opt_out else "opted_in", reply_text=text,
                                   outbound_message_id=outcome.message.id if outcome.message else None)

    # ------------------------------------------------------------------ admin helpers
    async def preview(self, text: str, history: list[dict[str, str]], language: str | None) -> OrchestrationResult:
        """Dry run for /ai/test: decisions + RAG + LLM + validation. Nothing is sent or stored
        except the AI interaction log."""
        rs = await load_runtime_settings(self.session, self.settings)
        lang = language or detect_language(text)
        earlier = [h["content"] for h in history if h.get("role") == "user"]
        decisions = await self.engine.decide(text, earlier, rs)
        if decisions.escalation.suppress_reply and not always:
            return OrchestrationResult(action="suppressed", decisions=decisions, prompt_version=self.prompt.version)
        if decisions.escalation.escalate:
            kind = "medical_handoff" if "medical_suitability" in decisions.escalation.reasons else "handoff"
            return OrchestrationResult(action="escalated", decisions=decisions,
                                       reply_text=safe_message(kind, lang), prompt_version=self.prompt.version)
        composed = await self.compose_reply(text=text, language=lang, decisions=decisions, history=history[-10:])
        await self._log(conversation_id=None, message_id=None, provider=self.llm.name, model=composed.model,
                        operation="test", intent=decisions.intent.intent.value, summary=composed.text,
                        decision={"validation_issues": composed.issues, "used_fallback": composed.used_fallback},
                        latency_ms=composed.latency_ms, success=composed.error_code is None,
                        error_code=composed.error_code)
        await self.session.commit()
        return OrchestrationResult(action="preview", reply_text=composed.text, decisions=decisions,
                                   validation_issues=composed.issues, knowledge_sources=composed.sources,
                                   prompt_version=self.prompt.version)

    async def reprocess(self, message_id: uuid.UUID, send: bool) -> OrchestrationResult:
        message = await self.messages.get(message_id)
        if message is None or message.direction != MessageDirection.INBOUND.value:
            raise NotFoundError("Inbound message not found")
        conversation = await self.session.get(Conversation, message.conversation_id)
        customer = await self.session.get(Customer, message.customer_id)
        assert conversation is not None and customer is not None
        if not send:
            return await self.preview(message.text_content or "", [], customer.preferred_language)
        sent_statuses = [DeliveryStatus.SENT.value, DeliveryStatus.DELIVERED.value, DeliveryStatus.READ.value]
        already = await self.session.scalar(
            select(Message).where(
                Message.idempotency_key.like(f"%:{message.meta_message_id}%"),
                Message.delivery_status.in_(sent_statuses),
            )
        )
        if already is not None:
            raise ConflictError("A reply to this message was already sent", code="already_replied")
        rs = await load_runtime_settings(self.session, self.settings)
        return await self.respond(
            conversation=conversation, customer=customer, message=message, text=message.text_content,
            language=customer.preferred_language or DEFAULT_LANGUAGE,
            idempotency_key=f"reprocess:{message.meta_message_id}:{uuid.uuid4().hex[:8]}",
            event_id=None, rs=rs, message_type=message.message_type,
        )


__all__ = ["AIOrchestrator", "ComposedReply", "Intent"]
