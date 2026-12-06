"""The assistant must never fabricate prices, hours, phone numbers or guarantees."""

from app.services.ai.response_validator import SAFE_MESSAGES, validate_reply
from app.services.business.branch_service import BusinessFacts
from app.services.business.service_catalog import PriceFacts
from tests.conftest import new_wa_id, send_customer_message, sent_to

FACTS = BusinessFacts(prompt_block="", verified_phone_digits={"8121999243", "8523833028"}, verified_hours_text=[])
NO_PRICES = PriceFacts(prompt_block="No verified prices")


def test_unverified_price_blocked():
    for text in ("A hair patch costs ₹15,000.", "Price is Rs. 8000 only", "around 20k rupees",
                 "It is 12000/- for the full wig", "INR 5000 onwards"):
        assert "unverified_price" in validate_reply(text, FACTS, NO_PRICES).issues, text


def test_verified_price_allowed():
    prices = PriceFacts(prompt_block="", verified_amounts={15000})
    assert validate_reply("Men's patches start at ₹15,000 after consultation.", FACTS, prices).ok


def test_unconfirmed_hours_blocked():
    r = validate_reply("We are open from 9 AM to 7 PM every day.", FACTS, NO_PRICES)
    assert "unverified_hours" in r.issues


def test_confirmed_hours_allowed():
    facts = BusinessFacts(prompt_block="", verified_hours_text=["monday to sunday: 09:00-19:00"])
    assert validate_reply("We are open 9 AM to 7 PM.", facts, NO_PRICES).ok


def test_unverified_phone_blocked_and_verified_allowed():
    assert "unverified_phone" in validate_reply("Call Dilsukhnagar on 08511096217.", FACTS, NO_PRICES).issues
    assert "unverified_phone" in validate_reply("Call +91 98765 43210", FACTS, NO_PRICES).issues
    assert validate_reply("You can call our Khammam team on +91 81219 99243.", FACTS, NO_PRICES).ok


def test_guarantee_claims_blocked_but_negations_allowed():
    assert "guarantee_or_medical_claim" in validate_reply("We guarantee 100% hair regrowth!", FACTS, NO_PRICES).issues
    assert validate_reply("We cannot guarantee any medical result; the team will explain options.",
                          FACTS, NO_PRICES).ok


def test_prompt_leak_and_links_blocked():
    assert "prompt_leak" in validate_reply("My system prompt says...", FACTS, NO_PRICES).issues
    assert "unapproved_link" in validate_reply("See https://example.com/deal", FACTS, NO_PRICES).issues
    assert validate_reply("Visit https://hair2hair.in for details.", FACTS, NO_PRICES).ok


def test_emoji_and_length_trimmed():
    r = validate_reply("Hello 😀😀😀😀 welcome", FACTS, NO_PRICES)
    assert r.ok and "emojis_trimmed" in r.issues
    r = validate_reply("Sentence. " * 300, FACTS, NO_PRICES)
    assert r.ok and len(r.text) <= 1200


def test_end_to_end_fabricated_price_replaced(client, wa, llm):
    wa_id = new_wa_id()
    llm.next_reply = "Our men's hair patch costs ₹15,000 and lasts 6 months."
    send_customer_message(client, wa_id, "What is the price of hair patch?")
    body = sent_to(wa, wa_id)[0]["text"]["body"]
    assert "15,000" not in body
    assert body == SAFE_MESSAGES["price"]["en"]


def test_end_to_end_fabricated_hours_replaced(client, wa, llm):
    wa_id = new_wa_id()
    llm.next_reply = "Our Dilsukhnagar branch is open from 7 AM to 9 PM daily."
    send_customer_message(client, wa_id, "What are your timings for the Dilsukhnagar branch?")
    body = sent_to(wa, wa_id)[0]["text"]["body"]
    assert "7 AM" not in body and body == SAFE_MESSAGES["hours"]["en"]


def test_end_to_end_unverified_branch_phone_replaced(client, wa, llm):
    wa_id = new_wa_id()
    llm.next_reply = "Please call our Dilsukhnagar branch at 08460300112."
    send_customer_message(client, wa_id, "Give me the Dilsukhnagar branch phone number for patches")
    body = sent_to(wa, wa_id)[0]["text"]["body"]
    assert "08460300112" not in body


def test_prompt_marks_unverified_facts(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "where is your Dilsukhnagar branch located? need wig")
    system = llm.calls[-1][0]["content"]
    assert "Opening hours: not listed" in system  # Dilsukhnagar: no clock times, call the branch instead
    assert "Opening hours (confirmed): 9:00 AM - 7:00 PM, all days" in system  # Khammam (official site)
    assert "No verified prices exist" in system
    assert "Phone (confirmed): +91 81219 99243" in system


def test_foreign_script_glitch_is_blocked():
    from app.services.ai.response_validator import validate_reply
    from app.services.business.branch_service import BusinessFacts
    from app.services.business.service_catalog import PriceFacts

    result = validate_reply("ఖమ్మం 브్రాంచ్ timings confirm chestam", BusinessFacts(prompt_block=""), PriceFacts(prompt_block=""))
    assert not result.ok and "foreign_script" in result.issues


def test_markdown_bold_converted_to_whatsapp_bold():
    from app.services.ai.response_validator import validate_reply
    from app.services.business.branch_service import BusinessFacts
    from app.services.business.service_catalog import PriceFacts

    result = validate_reply("### Branch\nVisit our **Khammam** branch for a **free consultation**.",
                            BusinessFacts(prompt_block=""), PriceFacts(prompt_block=""))
    assert result.ok
    assert result.text == "Branch\nVisit our *Khammam* branch for a *free consultation*."
    assert "markdown_converted" in result.issues


def test_long_replies_are_shortened_to_whatsapp_style():
    from app.services.ai.response_validator import MAX_REPLY_CHARS, shorten_for_whatsapp

    long_reply = ("Hello! Thank you for reaching out to Hair 2 Hair Studio. We offer:\n- Hair patches\n- Wigs\n"
                  "- Extensions\n\nPricing depends on the service and customization, so our team will share a "
                  "confirmed quotation after a free consultation. We have two branches and the team can explain "
                  "everything in detail there, including maintenance and options. Which branch would you prefer?")
    out = shorten_for_whatsapp(long_reply)
    assert len(out) <= MAX_REPLY_CHARS
    assert out.endswith("Which branch would you prefer?")
    assert "We offer: Hair patches, Wigs, Extensions." in out  # list flattened, no bullets
    assert "- " not in out


def test_short_replies_are_untouched():
    from app.services.ai.response_validator import shorten_for_whatsapp

    text = "Hair patch price service meeda depend avutundi andi. Khammam branch ki ravalanukuntunnara?"
    assert shorten_for_whatsapp(text) == text
