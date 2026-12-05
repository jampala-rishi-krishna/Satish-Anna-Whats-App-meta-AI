"""Combines intent, lead, escalation and safety decisions into one Jev request.

One `/v1/systemone` call carries all questions (they are evaluated in parallel against the
same state). On any Jev failure (disabled, timeout, 429, malformed answer) every decision
falls back to deterministic rules, so the webhook pipeline never crashes on Jev.
"""

from __future__ import annotations

import time
from typing import TypeVar

from app.core.exceptions import ProviderError
from app.core.logging import get_logger
from app.schemas.ai import DecisionBundle
from app.services.ai import escalation, intent_classifier, lead_scorer
from app.services.ai.jev_client import ChoiceAnswer, JevClient, NoulAnswer, ScoreAnswer
from app.services.ai.settings_store import RuntimeSettings
from app.services.privacy.pii import mask_pii

logger = get_logger(__name__)
JEV_MESSAGE_LIMIT = 500


def _state(text: str, recent_customer_messages: list[str], known_names: tuple[str, ...] = ()) -> str:
    """Minimal, PII-masked state for Jev.

    Only the current message (masked, <= 500 chars) plus non-identifying lead context: how many
    earlier customer messages exist. Earlier message TEXT is never sent (privacy audit 2026-12).
    """
    masked = mask_pii(text[:JEV_MESSAGE_LIMIT], known_names=known_names).text
    state = f"Latest customer message: {masked}"
    prior = len(recent_customer_messages)
    state += (f"\nContext: the customer has sent {prior} earlier message{'s' if prior != 1 else ''} "
              "in this conversation." if prior else "\nContext: first message in this conversation.")
    return state


class DecisionEngine:
    def __init__(self, jev: JevClient) -> None:
        self.jev = jev

    def _fallback(self, text: str, prior: int, rs: RuntimeSettings, error: str | None) -> DecisionBundle:
        intent = intent_classifier.fallback_classify(text)
        safety = escalation.fallback_safety(text)
        esc = escalation.decide(
            intent, safety, escalation.fallback_escalation_probs(intent, text),
            escalation_threshold=rs.escalation_probability_threshold,
            safety_threshold=rs.safety_block_threshold, provider="fallback",
        )
        return DecisionBundle(
            intent=intent, lead=lead_scorer.fallback_score(text, intent, prior), escalation=esc, safety=safety,
            provider="fallback", error=error,
        )

    async def decide(self, text: str, recent_customer_messages: list[str], rs: RuntimeSettings,
                     known_names: tuple[str, ...] = ()) -> DecisionBundle:
        prior = len(recent_customer_messages)
        if not self.jev.enabled:
            return self._fallback(text, prior, rs, "jev_not_configured")
        questions = {
            intent_classifier.QUESTION_NAME: intent_classifier.build_question(),
            **lead_scorer.build_questions(),
            **escalation.build_questions(),
        }
        start = time.perf_counter()
        try:
            result = await self.jev.decide(_state(text, recent_customer_messages, known_names), questions)  # type: ignore[arg-type]
            answers = result.response.answers
            jev_intent = intent_classifier.parse_answer(_as(answers[intent_classifier.QUESTION_NAME], ChoiceAnswer))
            intent = intent_classifier.reconcile(
                jev_intent, intent_classifier.fallback_classify(text), rs.intent_confidence_threshold
            )
            lead = lead_scorer.parse_answers({k: _as(v, ScoreAnswer) for k, v in answers.items() if k.startswith("lead_")})
            nouls = {k: _as(v, NoulAnswer) for k, v in answers.items() if k.startswith(("esc_", "safety_"))}
            safety = escalation.parse_safety(nouls)
            probs = escalation.parse_escalation_probs(nouls)
            # Deterministic safety net: a clear suitability question escalates even if Jev scores it low.
            if escalation.is_medical_suitability_question(text):
                probs["medical_suitability"] = max(probs.get("medical_suitability", 0.0), 0.9)
            esc = escalation.decide(
                intent, safety, probs,
                escalation_threshold=rs.escalation_probability_threshold,
                safety_threshold=rs.safety_block_threshold, provider="jev",
            )
        except (ProviderError, KeyError, ValueError, TypeError) as exc:
            code = exc.code if isinstance(exc, ProviderError) else type(exc).__name__
            logger.warning("jev_fallback", extra={"reason": code})
            bundle = self._fallback(text, prior, rs, code)
            bundle.latency_ms = int((time.perf_counter() - start) * 1000)
            return bundle
        return DecisionBundle(
            intent=intent, lead=lead, escalation=esc, safety=safety, provider="jev",
            latency_ms=int((time.perf_counter() - start) * 1000),
        )


T = TypeVar("T")


def _as(answer: object, kind: type[T]) -> T:
    if not isinstance(answer, kind):
        raise TypeError(f"expected {kind.__name__}")
    return answer
