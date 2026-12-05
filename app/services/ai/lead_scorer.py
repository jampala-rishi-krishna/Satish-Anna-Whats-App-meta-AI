"""Lead scoring on a 0-100 scale.

Five dimensions, each asked to Jev as an ordered `score` question (levels 0..3), then
weighted:

    purchase_intent        30
    service_relevance      25
    consultation_readiness 20
    urgency                15
    engagement             10

Bands: COLD 0-29, WARM 30-59, HOT 60-100.  purchase_intent label: LOW <1, MEDIUM <2, HIGH >=2.
"""

from __future__ import annotations

import re

from app.core.constants import LEAD_INTENTS, Intent
from app.schemas.ai import IntentDecision, LeadScoreDecision
from app.services.ai.jev_client import ScoreAnswer, ScoreQuestion

LEVELS = 4
DIMENSIONS: dict[str, tuple[int, str, list[str]]] = {
    "purchase_intent": (30, "How strongly does the customer intend to buy a hair solution?", [
        "No buying interest", "Curious or browsing", "Clear interest in a specific service",
        "Ready to buy or book now"]),
    "service_relevance": (25, "How relevant is the message to Hair 2 Hair Studio's hair services?", [
        "Unrelated to hair services", "Loosely related to hair", "Related to an H2H service category",
        "Names a specific H2H service"]),
    "consultation_readiness": (20, "How ready is the customer to come for a consultation or visit?", [
        "Not ready", "Might consider later", "Open to a consultation", "Asks to book or visit"]),
    "urgency": (15, "How urgent is the customer's need?", [
        "No urgency", "Some time in the future", "Soon (weeks)", "Immediately (days) or event-driven"]),
    "engagement": (10, "How engaged is the customer in this conversation?", [
        "Minimal / one word", "Short message", "Detailed question", "Detailed with personal context"]),
}


def build_questions() -> dict[str, ScoreQuestion]:
    return {
        f"lead_{name}": ScoreQuestion(instructions=instr, criteria=levels)
        for name, (_, instr, levels) in DIMENSIONS.items()
    }


def _band(score: int) -> str:
    return "HOT" if score >= 60 else "WARM" if score >= 30 else "COLD"


def _purchase_label(level: float) -> str:
    return "HIGH" if level >= 2 else "MEDIUM" if level >= 1 else "LOW"


def combine(levels: dict[str, float], provider: str) -> LeadScoreDecision:
    total = 0.0
    components: dict[str, float] = {}
    for name, (weight, _, _) in DIMENSIONS.items():
        level = max(0.0, min(float(levels.get(name, 0.0)), LEVELS - 1))
        points = weight * level / (LEVELS - 1)
        components[name] = round(points, 2)
        total += points
    score = int(round(total))
    return LeadScoreDecision(
        score=score,
        band=_band(score),
        purchase_intent=_purchase_label(levels.get("purchase_intent", 0.0)),
        components=components,
        provider=provider,
    )


def parse_answers(answers: dict[str, ScoreAnswer]) -> LeadScoreDecision:
    return combine({name: answers[f"lead_{name}"].score for name in DIMENSIONS}, provider="jev")


_URGENT = re.compile(r"\b(urgent|asap|today|tomorrow|this week|wedding|function|event|immediately)\b|jaldi|"
                     r"turant|ventane", re.I)
_BOOK = re.compile(r"\b(book|appointment|visit|come|slot|consult)", re.I)


def fallback_score(text: str | None, intent: IntentDecision, prior_customer_messages: int) -> LeadScoreDecision:
    message = text or ""
    words = len(message.split())
    specific = intent.intent in LEAD_INTENTS - {Intent.SERVICE_ENQUIRY, Intent.PRICE_ENQUIRY}
    levels = {
        "purchase_intent": 2.0 if intent.intent in (Intent.APPOINTMENT_REQUEST, Intent.CONSULTATION_REQUEST)
        else 1.5 if intent.intent == Intent.PRICE_ENQUIRY
        else 1.0 if intent.intent in LEAD_INTENTS else 0.0,
        "service_relevance": 3.0 if specific else 2.0 if intent.intent in LEAD_INTENTS else 0.5,
        "consultation_readiness": 3.0 if _BOOK.search(message) else 1.0 if intent.intent in LEAD_INTENTS else 0.0,
        "urgency": 3.0 if _URGENT.search(message) else 0.5,
        "engagement": min(3.0, words / 8 + min(prior_customer_messages, 4) * 0.25),
    }
    return combine(levels, provider="fallback")
