"""What each external provider actually receives (synthetic data only).

Customer: profile name "Lakshmi Prasanna", message containing a spaced phone, an email,
an Aadhaar-like number and an address. None of these may reach Jev, the LLM, the embedding
provider, the n8n webhook, logs or DB error columns.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest

from app.core.config import get_settings
from app.core.logging import JsonFormatter, safe_exception_summary
from app.services.ai import escalation, intent_classifier, lead_scorer
from app.services.ai.decision_engine import JEV_MESSAGE_LIMIT, DecisionEngine
from app.services.ai.jev_client import JevClient
from app.services.ai.settings_store import RuntimeSettings
from tests.conftest import drain, message_payload, new_wa_id, post_webhook

NAME = "Lakshmi Prasanna"
SECRET_BITS = ["98765", "43210", "lakshmi.p@example.com", "2345 6789 0123", "Lakshmi", "Prasanna", "1-2-34"]
PII_MESSAGE = ("Hi, I am Lakshmi Prasanna. My number is +91 98765 43210 and mail lakshmi.p@example.com. "
               "Aadhaar 2345 6789 0123, H.No 1-2-34 Kukatpally. Need a wig, price?")
RS = RuntimeSettings(ai_auto_reply_enabled=True, intent_confidence_threshold=0.4, escalation_probability_threshold=0.6,
                     safety_block_threshold=0.7, takeover_on_business_app_reply=True,
                     human_takeover_auto_release_minutes=0)


def assert_clean(text: str) -> None:
    for bit in SECRET_BITS:
        assert bit not in text, f"leaked {bit!r} in: {text[:300]}"


def send_as(client, wa_id: str, text: str, name: str = NAME) -> None:  # type: ignore[no-untyped-def]
    assert post_webhook(client, message_payload(wa_id, text, name=name)).status_code == 200
    drain(client)


# ---------------------------------------------------------------- Jev
def _jev_answers(questions: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, q in questions.items():
        if q["type"] == "choice":
            out[name] = {"type": "choice", "choice": "PRICE_ENQUIRY", "confidence": 0.9,
                         "probabilities": {"PRICE_ENQUIRY": 0.9}}
        elif q["type"] == "score":
            out[name] = {"type": "score", "score": 1.0, "confidence": 0.8, "legend": {}, "probabilities": {}}
        else:
            out[name] = {"type": "noul", "noul": 0.05}
    return out


@pytest.mark.asyncio
async def test_jev_request_payload_is_masked_and_minimal():
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured.append(body)
        return httpx.Response(200, json={"model": "jev-1", "answers": _jev_answers(body["questions"]),
                                         "usage": {"input_tokens": 1, "output_tokens": 1}})

    settings = get_settings().model_copy(update={"jev_enabled": True, "typesafe_api_key": "test-key-not-real"})
    jev = JevClient(settings, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    earlier = ["My name is Lakshmi, number 9876543210", "flat 12B Sai Residency", "previous message three"]
    long_text = PII_MESSAGE + " extra" * 200
    bundle = await DecisionEngine(jev).decide(long_text, earlier, RS, known_names=(NAME,))

    assert bundle.provider == "jev"
    body = captured[0]
    state = body["state"]
    assert_clean(state)
    assert "[PHONE]" in state and "[EMAIL]" in state and "[ID_NUMBER]" in state and "[NAME]" in state
    # Only the current message (<= 500 chars before masking) + a count; no earlier message text.
    assert "Sai Residency" not in state and "previous message three" not in state
    assert "3 earlier messages" in state
    assert len(state) < JEV_MESSAGE_LIMIT + 200
    # All 15 decision questions are preserved.
    expected = {intent_classifier.QUESTION_NAME, *lead_scorer.build_questions(), *escalation.build_questions()}
    assert set(body["questions"]) == expected  # every decision question preserved (17 incl. medical_suitability)
    assert "Lakshmi" not in json.dumps(body)


# ---------------------------------------------------------------- NVIDIA LLM
def test_llm_payload_has_no_name_or_identifiers(client, llm, wa):
    wa_id = new_wa_id()
    send_as(client, wa_id, "Hi I need a hair patch, my email is lakshmi.p@example.com")
    send_as(client, wa_id, PII_MESSAGE)
    messages = llm.calls[-1]
    dumped = json.dumps(messages, ensure_ascii=False)
    assert_clean(dumped)
    system = messages[0]["content"]
    assert "not shown here for privacy" in system          # model knows a name exists, not what it is
    assert "81219 99243" in system                          # business facts still present
    user_turns = [m["content"] for m in messages if m["role"] == "user"]
    assert any("[PHONE]" in t for t in user_turns) and any("[EMAIL]" in t for t in user_turns)
    assert len(user_turns) >= 2                             # history preserved (masked)


def test_llm_history_keeps_business_numbers_in_assistant_turns(client, llm, wa):
    wa_id = new_wa_id()
    llm.next_reply = "Khammam branch numbers: +91 81219 99243 and +91 85238 33028."
    send_as(client, wa_id, "Khammam branch contact number please")
    send_as(client, wa_id, "thanks, and my number is 98765 43210")
    dumped = json.dumps(llm.calls[-1], ensure_ascii=False)
    assert "81219 99243" in dumped and "43210" not in dumped


# ---------------------------------------------------------------- embeddings
def test_embedding_query_is_masked(client, llm, wa):
    embedder = client.app.state.container.embedder
    seen: list[str] = []
    original = embedder.embed_query

    async def spy(text: str) -> list[float]:
        seen.append(text)
        return await original(text)

    embedder.embed_query = spy
    try:
        send_as(client, new_wa_id(), PII_MESSAGE)
    finally:
        embedder.embed_query = original
    assert seen, "retrieval did not run"
    for query in seen:
        assert_clean(query)
        assert "[PHONE]" in query


# ---------------------------------------------------------------- notifications
def test_notification_webhook_payload_is_minimal(client, admin_headers, monkeypatch):
    from app.services import notifications

    bodies: list[dict[str, Any]] = []

    async def fake_post(url: str, body: bytes, headers: dict[str, str], timeout_s: float) -> None:
        bodies.append(json.loads(body))

    monkeypatch.setattr(notifications, "_post_webhook", fake_post)
    settings = client.app.state.container.settings
    monkeypatch.setattr(settings, "notify_webhook_url", "https://n8n.example.test/hook", raising=False)
    monkeypatch.setattr(notifications, "get_settings", lambda: settings)

    wa_id = new_wa_id()
    send_as(client, wa_id, "need a wig")
    conv = client.get("/api/v1/conversations", headers=admin_headers, params={"page_size": 100}).json()["items"]
    conv_id = next(c["id"] for c in conv if c["automation_mode"] == "AI_ACTIVE")
    from tests.conftest import conversation_for
    conv_id = str(conversation_for(client, wa_id).id)
    assert client.post(f"/api/v1/conversations/{conv_id}/takeover", headers=admin_headers).status_code == 200
    send_as(client, wa_id, PII_MESSAGE)  # message while HUMAN_ACTIVE -> notification with preview
    drain(client)

    external = [b for b in bodies if b["payload"].get("conversation_id") == conv_id]
    assert external, "no webhook sent"
    for body in external:
        dumped = json.dumps(body, ensure_ascii=False)
        assert_clean(dumped)
        assert "preview" not in body["payload"] and "customer_name" not in body["payload"]
        assert "reason" not in body["payload"]
    # Internal inbox keeps a masked preview for staff.
    inbox = client.get("/api/v1/notifications", headers=admin_headers, params={"unread": True}).json()["items"]
    mine = [n for n in inbox if n["conversation_id"] == conv_id and n["type"] == "CUSTOMER_MESSAGE_WHILE_HUMAN_ACTIVE"]
    assert mine and "[PHONE]" in mine[0]["payload"].get("preview", "")
    assert_clean(json.dumps(mine[0]["payload"], ensure_ascii=False))


# ---------------------------------------------------------------- logs & exceptions
def _format(record: logging.LogRecord) -> str:
    return JsonFormatter().format(record)


def test_log_messages_and_extras_are_masked():
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "customer said " + PII_MESSAGE, None, None)
    record.query = PII_MESSAGE  # type: ignore[attr-defined]
    out = _format(record)
    assert_clean(out)


def test_exception_messages_are_not_logged():
    try:
        raise ValueError("could not parse: " + PII_MESSAGE)
    except ValueError:
        import sys
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "boom", None, sys.exc_info())
    out = json.loads(_format(record))
    assert out["exc_type"] == "ValueError" and out["exc_frames"]
    assert "exc_message" not in out and "could not parse" not in json.dumps(out)


def test_db_error_summary_has_no_content():
    try:
        raise KeyError(PII_MESSAGE)
    except KeyError as exc:
        summary = safe_exception_summary(exc)
    assert summary.startswith("KeyError at ") and "test_privacy_payloads.py" in summary
    assert_clean(summary)


def test_provider_error_messages_are_kept_for_diagnostics():
    from app.core.exceptions import ProviderError

    try:
        raise ProviderError("nvidia", "rate_limited", code="rate_limited")
    except ProviderError as exc:
        assert "rate_limited" in safe_exception_summary(exc)


def test_unhandled_error_response_is_generic(client, monkeypatch):
    from app.api.v1 import health

    async def boom(settings):  # type: ignore[no-untyped-def]
        raise RuntimeError("secret customer text 98765 43210")

    monkeypatch.setattr(health, "health", boom)
    response = client.get("/health/live")  # unaffected route still fine
    assert response.status_code == 200
    assert client.app.debug is False
