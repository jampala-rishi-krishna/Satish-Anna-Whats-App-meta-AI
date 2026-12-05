"""Intent classification: Jev `choice` question + deterministic multilingual fallback."""

from __future__ import annotations

import re

from app.core.constants import INTENT_DESCRIPTIONS, Intent
from app.schemas.ai import IntentDecision
from app.services.ai.jev_client import ChoiceAnswer, ChoiceQuestion

QUESTION_NAME = "intent"


def build_question() -> ChoiceQuestion:
    return ChoiceQuestion(
        instructions=(
            "Classify the customer's latest WhatsApp message to Hair 2 Hair Studio, a non-surgical "
            "hair replacement business (hair patches, wigs, extensions, bonding, weaving). Messages may "
            "be in English, Hindi, Telugu or romanised Hindi/Telugu and may contain spelling mistakes."
        ),
        criteria={intent.value: desc for intent, desc in INTENT_DESCRIPTIONS.items()},
    )


def parse_answer(answer: ChoiceAnswer) -> IntentDecision:
    return IntentDecision(
        intent=Intent(answer.choice),
        confidence=answer.confidence,
        probabilities={k: round(v, 4) for k, v in answer.probabilities.items()},
        provider="jev",
    )


# Ordered: earlier rules win. Patterns cover English, romanised Hindi/Telugu and native script.
_RULES: list[tuple[Intent, re.Pattern[str]]] = [
    (Intent.HUMAN_REQUEST, re.compile(
        r"\b(human(?!\s*hair)|real person|agent|staff|owner|manager|talk to (someone|person)|call me|"
        r"phone (me|call)|speak to)\b|baat karni|call karo|call cheyandi|మనిషి|कॉल", re.I)),
    (Intent.COMPLAINT, re.compile(
        r"\b(complain|complaint|worst|bad service|not happy|unhappy|disappointed|cheated|fraud|"
        r"problem with|issue with|itching|rash|fell off|came off|poor quality)\b|shikayat|bekar|"
        r"బాలేదు|शिकायत", re.I)),
    (Intent.REFUND_OR_PAYMENT, re.compile(
        r"\b(refund|money back|payment|paid|upi|invoice|bill|emi|advance)\b|paisa wapas|రీఫండ్", re.I)),
    (Intent.CHEMOTHERAPY_WIG_ENQUIRY, re.compile(
        r"\b(chemo|chemotherapy|cancer|alopecia|medical wig)\b|కీమో|कीमो", re.I)),
    (Intent.WHOLESALE_ENQUIRY, re.compile(r"\b(wholesale|bulk|dealer|distributor|reseller)\b", re.I)),
    (Intent.PRICE_ENQUIRY, re.compile(
        r"\b(price|prices|pricing|cost|costs|rate|rates|charges?|fees?|how much|budget|amount|"
        r"kitna|kitne|entha|dhara|rs\.?|inr|rupees?)\b|₹|ధర|ఎంత|कीमत|कितना", re.I)),
    (Intent.BUSINESS_HOURS_ENQUIRY, re.compile(
        r"\b(timing|timings|hours|open|close|closing|opening|sunday|holiday|working time)\b|"
        r"kab khul|samayam|సమయం|సమయాలు|టైమింగ్|खुलती|खुलता|बंद होता|टाइम|समय", re.I)),
    # Booking/consultation are checked before location: "book a consultation at the Khammam branch".
    (Intent.CONSULTATION_REQUEST, re.compile(
        r"\b(consult|consultation|check ?up|assessment)\b|కన్సల్టేషన్|कंसल्टेशन|परामर्श", re.I)),
    (Intent.APPOINTMENT_REQUEST, re.compile(
        r"\b(appointment|book|booking|slot|visit|reschedule|schedule|come tomorrow|come today)\b|"
        r"అపాయింట్‌మెంట్|अपॉइंटमेंट", re.I)),
    (Intent.LOCATION_ENQUIRY, re.compile(
        r"\b(address|location|where|directions?|map|branch|near|located)\b|kahan|ekkada|"
        r"ఎక్కడ|కహాఁ|अड्रेस|कहाँ|पता|అడ్రస్", re.I)),
    (Intent.HAIR_PATCH_ENQUIRY, re.compile(
        r"\b(patch|patches|hair system|non[- ]?surgical|hair replacement|toupee|baldness|bald)\b|"
        r"ganja|गंजा|బట్టతల", re.I)),
    (Intent.EXTENSION_ENQUIRY, re.compile(
        r"\b(extension|extensions|i[- ]?tip|clip[- ]?in)\b|एक्सटेंशन|ఎక్స్‌టెన్షన్|ఎక్స్టెన్షన్", re.I)),
    (Intent.HAIR_BONDING_ENQUIRY, re.compile(r"\b(bonding|bond)\b", re.I)),
    (Intent.HAIR_WEAVING_ENQUIRY, re.compile(r"\b(weaving|weave)\b", re.I)),
    (Intent.WIG_ENQUIRY, re.compile(r"\b(wig|wigs)\b|విగ్|विग", re.I)),
    (Intent.ORDER_ENQUIRY, re.compile(r"\b(order|delivery|courier|shipped|tracking|dispatch)\b", re.I)),
    (Intent.FOLLOW_UP, re.compile(r"\b(follow ?up|any update|still waiting|reminder|as discussed)\b", re.I)),
    (Intent.SERVICE_ENQUIRY, re.compile(
        r"\b(service|services|treatment|hair loss|hair fall|thinning|products?|solution)\b|"
        r"baal jhad|jutte|జుట్టు|बाल", re.I)),
    (Intent.GREETING, re.compile(
        r"^\s*(hi+|hello+|hey+|hii+|namaste|namaskar|good (morning|afternoon|evening)|"
        r"నమస్తే|नमस्ते)\W*$", re.I)),
]


def fallback_classify(text: str | None) -> IntentDecision:
    message = (text or "").strip()
    for intent, pattern in _RULES:
        if pattern.search(message):
            return IntentDecision(intent=intent, confidence=0.5, provider="fallback")
    return IntentDecision(intent=Intent.OTHER, confidence=0.3, provider="fallback")


def reconcile(jev: IntentDecision, heuristic: IntentDecision, threshold: float) -> IntentDecision:
    """Prefer Jev unless it is under-confident and the heuristic found a concrete intent."""
    if jev.confidence >= threshold or heuristic.intent == Intent.OTHER:
        return jev
    return heuristic.model_copy(update={"provider": "fallback(low_jev_confidence)"})
