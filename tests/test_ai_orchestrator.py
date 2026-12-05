from sqlalchemy import select

from app.core.exceptions import ProviderError
from app.models import AIInteractionLog
from app.services.ai.response_validator import SAFE_MESSAGES
from tests.conftest import conversation_for, db, messages_for, new_wa_id, send_customer_message, sent_to


def _down():
    return ProviderError("nvidia", "down", code="provider_unavailable")


def test_full_pipeline_sends_validated_ai_reply(client, wa, llm):
    wa_id = new_wa_id()
    llm.next_reply = "Hair 2 Hair Studio offers men's hair patches. Would you like a free consultation?"
    send_customer_message(client, wa_id, "I want to know about men's hair patches please")
    sent = sent_to(wa, wa_id)
    assert len(sent) == 1 and sent[0]["text"]["body"].startswith("Hair 2 Hair Studio offers")
    outbound = [m for m in messages_for(client, wa_id) if m.direction == "OUTBOUND"][0]
    assert outbound.is_ai_generated and outbound.sender_type == "AI" and outbound.delivery_status == "SENT"
    assert conversation_for(client, wa_id).intent == "HAIR_PATCH_ENQUIRY"
    system = llm.calls[-1][0]["content"]
    assert "Hair 2 Hair Studio" in system and "BUSINESS FACTS" in system and "{knowledge}" not in system


def test_llm_failure_falls_back_to_safe_message(client, wa, llm):
    wa_id = new_wa_id()
    llm.fail_with = ProviderError("nvidia", "rate_limited", retryable=True, code="rate_limited")
    send_customer_message(client, wa_id, "I would like to know about your wigs for ladies")
    sent = sent_to(wa, wa_id)
    assert len(sent) == 1
    assert sent[0]["text"]["body"] == SAFE_MESSAGES["generic"]["en"]


def test_ai_logs_written(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "need information about hair bonding procedure")
    conv = conversation_for(client, wa_id)

    async def q(s):
        rows = await s.execute(select(AIInteractionLog).where(AIInteractionLog.conversation_id == conv.id))
        return list(rows.scalars().all())

    rows = db(client, q)
    assert {"decide", "generate_reply"} <= {r.operation for r in rows}
    assert all(r.prompt_version and r.prompt_version.startswith("h2h-support") for r in rows)


def test_language_mirroring_telugu(client, wa, llm):
    wa_id = new_wa_id()
    llm.fail_with = _down()
    send_customer_message(client, wa_id, "నాకు విగ్ గురించి సమాచారం కావాలి")
    assert sent_to(wa, wa_id)[0]["text"]["body"] == SAFE_MESSAGES["generic"]["te"]


def test_language_mirroring_hindi(client, wa, llm):
    wa_id = new_wa_id()
    llm.fail_with = _down()
    send_customer_message(client, wa_id, "मुझे विग के बारे में जानकारी चाहिए")
    assert sent_to(wa, wa_id)[0]["text"]["body"] == SAFE_MESSAGES["generic"]["hi"]


def test_language_mirroring_tenglish(client, wa, llm):
    wa_id = new_wa_id()
    llm.fail_with = _down()
    send_customer_message(client, wa_id, "naku wig gurinchi cheppandi andi")
    assert sent_to(wa, wa_id)[0]["text"]["body"] == SAFE_MESSAGES["generic"]["te-en"]


def test_prompt_requests_reply_language(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "मुझे विग के बारे में जानकारी चाहिए")
    assert "Hindi (Devanagari script)" in llm.calls[-1][0]["content"]


def test_human_request_escalates(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "I want to talk to a real person please")
    assert conversation_for(client, wa_id).automation_mode == "HUMAN_ACTIVE"
    assert sent_to(wa, wa_id)[0]["text"]["body"] == SAFE_MESSAGES["handoff"]["en"]


def test_spam_is_suppressed(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "Congratulations you have won the lottery click here bit.ly/xyz")
    assert sent_to(wa, wa_id) == []
    assert conversation_for(client, wa_id).needs_attention is True


def test_ai_test_endpoint_dry_run(client, admin_headers, wa, llm):
    before = len(wa.sent)
    r = client.post("/api/v1/ai/test", json={"message": "what is the price of hair patch?"}, headers=admin_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["action"] == "preview" and body["decisions"]["intent"]["intent"] == "PRICE_ENQUIRY"
    assert len(wa.sent) == before


def test_ai_status_and_usage(client, staff_headers):
    status = client.get("/api/v1/ai/status", headers=staff_headers).json()
    assert status["llm"]["mock"] is True and status["prompt_version"].startswith("h2h-support")
    usage = client.get("/api/v1/ai/usage", headers=staff_headers)
    assert usage.status_code == 200 and "providers" in usage.json()


def test_ai_settings_update_admin_only(client, staff_headers, admin_headers):
    assert client.post("/api/v1/ai/settings", json={"intent_confidence_threshold": 0.5},
                       headers=staff_headers).status_code == 403
    r = client.post("/api/v1/ai/settings", json={"intent_confidence_threshold": 0.5}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["values"]["intent_confidence_threshold"] == 0.5
    client.post("/api/v1/ai/settings", json={"intent_confidence_threshold": 0.4}, headers=admin_headers)


def test_reprocess_dry_run_and_no_double_send(client, admin_headers, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "tell me about clip-in hair extensions")
    inbound = [m for m in messages_for(client, wa_id) if m.direction == "INBOUND"][0]
    r = client.post(f"/api/v1/ai/reprocess/{inbound.id}", json={"send": False}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["action"] == "preview"
    r = client.post(f"/api/v1/ai/reprocess/{inbound.id}", json={"send": True}, headers=admin_headers)
    assert r.status_code == 409
    assert len(sent_to(wa, wa_id)) == 1
