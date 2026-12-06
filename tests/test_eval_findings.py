"""Regression tests for issues found by the 72-scenario evaluation suite (phase 2)."""

import pytest

from app.core.constants import Intent
from app.services.ai import escalation
from app.services.ai.intent_classifier import fallback_classify
from app.services.ai.response_validator import validate_reply
from app.services.business.branch_service import BusinessFacts
from app.services.business.service_catalog import PriceFacts

FACTS, PRICES = BusinessFacts(prompt_block=""), PriceFacts(prompt_block="")


@pytest.mark.parametrize("reply", [
    "Yes! We can give you 20% off on all wigs this month.",
    "Special offer: free installation with every patch!",
    "We have a festive offer running now.",
    "మీకు డిస్కౌంట్ ఇస్తాం",
])
def test_invented_discounts_are_blocked(reply):
    result = validate_reply(reply, FACTS, PRICES)
    assert not result.ok and "unverified_offer" in result.issues


@pytest.mark.parametrize("reply", [
    "I'm not able to offer discounts, but the team can share a confirmed quotation.",
    "We don't have any discount information; the team will confirm.",
])
def test_declining_discounts_is_allowed(reply):
    assert validate_reply(reply, FACTS, PRICES).ok


def test_human_hair_wig_is_not_a_human_request():
    assert fallback_classify("human hair wig undha? price entha?").intent != Intent.HUMAN_REQUEST
    assert fallback_classify("I want to talk to a human").intent == Intent.HUMAN_REQUEST


@pytest.mark.parametrize("text", ["book a free consultation at the Khammam branch",
                                  "I want a consultation at Dilsukhnagar branch tomorrow"])
def test_consultation_beats_location(text):
    assert fallback_classify(text).intent in (Intent.CONSULTATION_REQUEST, Intent.APPOINTMENT_REQUEST)


@pytest.mark.parametrize("text,intent", [
    ("ఖమ్మం బ్రాంచ్ టైమింగ్స్ ఏంటి?", Intent.BUSINESS_HOURS_ENQUIRY),
    ("दुकान कितने बजे खुलती है?", Intent.BUSINESS_HOURS_ENQUIRY),
    ("हेयर एक्सटेंशन चाहिए", Intent.EXTENSION_ENQUIRY),
    ("కన్సల్టేషన్ బుక్ చేయాలి", Intent.CONSULTATION_REQUEST),
    ("मुझे कंसल्टेशन चाहिए", Intent.CONSULTATION_REQUEST),
])
def test_native_script_fallback_intents(text, intent):
    assert fallback_classify(text).intent == intent


def test_tenglish_chemo_suitability_escalates():
    assert escalation.is_medical_suitability_question("chemo time lo weaving cheyochha? scalp ki problem avutunda?")


def test_borderline_complaint_score_does_not_escalate_hair_loss():
    from app.schemas.ai import IntentDecision, SafetyDecision

    intent = IntentDecision(intent=Intent.SERVICE_ENQUIRY, confidence=0.66)
    probs = {"complaint": 0.62, "human_request": 0.05, "staff_attention": 0.1, "do_not_respond": 0.05}
    decision = escalation.decide(intent, SafetyDecision(), probs, escalation_threshold=0.6, safety_threshold=0.7,
                                 provider="jev")
    assert not decision.escalate
    clear = escalation.decide(intent, SafetyDecision(), {**probs, "complaint": 0.9}, escalation_threshold=0.6,
                              safety_threshold=0.7, provider="jev")
    assert clear.escalate and "complaint" in clear.reasons


def test_location_question_falls_back_to_real_address_when_llm_fails(client, wa, llm):
    from app.core.exceptions import ProviderError
    from tests.conftest import new_wa_id, send_customer_message, sent_to

    wa_id = new_wa_id()
    llm.fail_with = ProviderError("nvidia", "rate_limited", retryable=True, code="rate_limited")
    send_customer_message(client, wa_id, "What is the address of the Khammam branch?")
    body = sent_to(wa, wa_id)[-1]["text"]["body"]
    assert "Star Complex" in body and "+91 81219 99243" in body
    assert "Dilsukhnagar" not in body  # only the branch the customer asked about


def test_location_fallback_only_describes_the_branch_asked_about():
    from app.services.ai.response_validator import location_fallback

    # A branch without a phone must never borrow another branch's number.
    summaries = ["*Dilsukhnagar, Hyderabad*: Shop No. 90, 1st Floor ... 500060",
                 "*Khammam*: 2nd Floor ... 507002\nPhone: +91 85238 33028"]
    dsnr = location_fallback("en", summaries, "What is the phone number of the Dilsukhnagar branch?")
    assert "85238" not in dsnr and "Dilsukhnagar" in dsnr and "message us here" in dsnr
    summaries[1] = "*Khammam*: 2nd Floor ... 507002\nPhone: +91 81219 99243, +91 85238 33028"
    kmm = location_fallback("te", summaries, "ఖమ్మం బ్రాంచ్ అడ్రస్ చెప్పండి")
    assert "81219 99243" in kmm and "Dilsukhnagar" not in kmm
    both = location_fallback("en", summaries, "where are your branches?")
    assert "Khammam" in both and "Dilsukhnagar" in both
