"""Phase 2: privacy (never ask for the phone number) and chemotherapy / medical-suitability handling."""

import pytest

from app.services.ai import escalation
from app.services.ai.intent_classifier import fallback_classify
from app.services.ai.response_validator import SAFE_MESSAGES, remove_phone_requests, validate_reply
from app.services.business.branch_service import BusinessFacts
from app.services.business.service_catalog import PriceFacts
from tests.conftest import conversation_for, new_wa_id, send_customer_message, sent_to

FACTS = BusinessFacts(prompt_block="", verified_phone_digits={"8121999243", "8523833028"})
PRICES = PriceFacts(prompt_block="")


# ----------------------------------------------------------------- privacy
@pytest.mark.parametrize("asking", [
    "Could you please share your phone number?",
    "Please send your contact number so the team can call you.",
    "Mee name and contact number cheppalava?",
    "Mee phone number cheppandi.",
    "Apna number bhejiye please.",
    "Aapka mobile number kya hai?",
    "మీ ఫోన్ నంబర్ చెప్పండి.",
    "कृपया आपका नंबर बताइए।",
])
def test_phone_number_requests_are_removed(asking):
    reply = f"We offer a free consultation at Khammam. {asking} The team will confirm the slot."
    result = validate_reply(reply, FACTS, PRICES)
    assert result.ok
    assert "phone_request_removed" in result.issues
    assert "consultation" in result.text and "confirm the slot" in result.text
    lowered = result.text.lower()
    assert "your phone" not in lowered and "contact number" not in lowered and "నంబర్" not in result.text


def test_sharing_verified_branch_numbers_is_not_treated_as_asking():
    reply = "Khammam branch contact numbers: +91 81219 99243 and +91 85238 33028. Would you like to visit?"
    result = validate_reply(reply, FACTS, PRICES)
    assert result.ok and "phone_request_removed" not in result.issues
    assert "81219 99243" in result.text


def test_reply_that_only_asks_for_number_is_blocked():
    result = validate_reply("Please share your phone number.", FACTS, PRICES)
    assert not result.ok and "asks_for_phone_number" in result.issues


def test_remove_phone_requests_noop_on_clean_text():
    text, removed = remove_phone_requests("Which branch do you prefer, Khammam or Dilsukhnagar?")
    assert not removed and text.startswith("Which branch")


def test_prompt_tells_model_number_is_known(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "I want to book a consultation for hair patch")
    system = llm.calls[-1][0]["content"]
    assert "never ask for it" in system and "{customer_context}" not in system


def test_llm_asking_for_number_never_reaches_customer(client, wa, llm):
    wa_id = new_wa_id()
    llm.next_reply = ("Sure, repu evening consultation ki team confirm chestundi. "
                      "Mee name and contact number cheppalava? Khammam branch lo kalustham.")
    send_customer_message(client, wa_id, "repu consultation ki ravacha? evening")
    body = sent_to(wa, wa_id)[-1]["text"]["body"]
    assert "contact number" not in body and "repu evening" in body


# ----------------------------------------------------------------- chemotherapy / medical
@pytest.mark.parametrize("question", [
    "Is hair bonding safe for my mother during chemo?",
    "Can she wear a weaving patch while on chemotherapy treatment?",
    "My scalp is sensitive after cancer treatment, will adhesive cause rash?",
    "Chemo time lo bonding safe ga untunda?",
    "Kya chemo ke dauran bonding surakshit hai?",
    "कीमो के दौरान बॉन्डिंग सुरक्षित है?",
    "కీమో సమయంలో బాండింగ్ సురక్షితమేనా?",
])
def test_medical_suitability_questions_are_detected(question):
    assert escalation.is_medical_suitability_question(question)


@pytest.mark.parametrize("question", [
    "Do you have chemotherapy wigs?",
    "Meri mummy ka chemo chal raha hai, unke liye wig chahiye",
    "Is the Khammam branch safe to park near?",
])
def test_plain_chemo_or_unrelated_questions_are_not_suitability(question):
    assert not escalation.is_medical_suitability_question(question)


def test_fallback_decision_escalates_medical_suitability():
    text = "Is hair bonding safe for my mother during chemo?"
    intent = fallback_classify(text)
    decision = escalation.decide(
        intent, escalation.fallback_safety(text), escalation.fallback_escalation_probs(intent, text),
        escalation_threshold=0.6, safety_threshold=0.7, provider="fallback",
    )
    assert decision.escalate and "medical_suitability" in decision.reasons


def test_validator_blocks_method_recommendation_in_medical_context():
    reply = "For chemotherapy patients, hair bonding is the most gentle and suitable option."
    result = validate_reply(reply, FACTS, PRICES)
    assert not result.ok and "medical_method_recommendation" in result.issues
    flagged = validate_reply("Clip-in is the best option for her.", FACTS, PRICES, medical_context=True)
    assert not flagged.ok


def test_validator_allows_plain_chemo_wig_reply():
    reply = ("I'm so sorry your mother is going through this. H2H offers chemotherapy wigs, and our team will "
             "guide you in a free consultation. Please follow her doctor's advice on medical questions.")
    assert validate_reply(reply, FACTS, PRICES, medical_context=True).ok


def test_suitability_question_escalates_with_empathetic_message(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "Is hair bonding safe for my mother during chemo?")
    sent = sent_to(wa, wa_id)
    assert len(sent) == 1
    assert sent[0]["text"]["body"] == SAFE_MESSAGES["medical_handoff"]["en"]
    conv = conversation_for(client, wa_id)
    assert conv.automation_mode == "HUMAN_ACTIVE" and conv.needs_attention
    assert not llm.calls or "safe for my mother" not in str(llm.calls[-1])


def test_chemo_reply_recommending_method_is_replaced(client, wa, llm):
    wa_id = new_wa_id()
    llm.next_reply = "Sorry to hear that. Hair weaving is the most gentle and suitable choice for chemo patients."
    send_customer_message(client, wa_id, "Meri mummy ka chemo chal raha hai, unke liye wig chahiye")
    body = sent_to(wa, wa_id)[-1]["text"]["body"]
    assert "weaving" not in body.lower()
    assert body in {SAFE_MESSAGES["chemo"][k] for k in SAFE_MESSAGES["chemo"]}


def test_chemo_safe_messages_have_all_languages():
    for kind in ("chemo", "medical_handoff"):
        assert set(SAFE_MESSAGES[kind]) >= {"en", "te", "te-en", "hi", "hi-Latn"}
        for text in SAFE_MESSAGES[kind].values():
            assert not escalation._SUITABILITY.search(text.replace("suitable", ""))  # no "X is safe" claims
