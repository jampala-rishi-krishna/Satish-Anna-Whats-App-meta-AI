import json

import httpx
import pytest

from app.core.config import Settings
from app.core.constants import Intent
from app.core.exceptions import ProviderError
from app.services.ai import escalation, intent_classifier, jev_client, lead_scorer
from app.services.ai.decision_engine import DecisionEngine
from app.services.ai.jev_client import JevClient
from app.services.ai.settings_store import RuntimeSettings


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    monkeypatch.setattr(jev_client, "backoff_delay", lambda *a, **k: 0)


def _settings(**kw):
    base = dict(jev_enabled=True, typesafe_api_key="tk", jev_max_retries=1)
    base.update(kw)
    return Settings(_env_file=None, **base)


RS = RuntimeSettings(ai_auto_reply_enabled=True, intent_confidence_threshold=0.4,
                     escalation_probability_threshold=0.6, safety_block_threshold=0.7,
                     takeover_on_business_app_reply=True, human_takeover_auto_release_minutes=0)


def _questions():
    return {intent_classifier.QUESTION_NAME: intent_classifier.build_question(), **lead_scorer.build_questions(),
            **escalation.build_questions()}


def _answers(intent="PRICE_ENQUIRY", conf=0.8, human=0.05):
    answers = {"intent": {"type": "choice", "choice": intent, "confidence": conf,
                          "probabilities": {intent: conf, "OTHER": 1 - conf}}}
    for name in lead_scorer.DIMENSIONS:
        answers[f"lead_{name}"] = {"type": "score", "score": 2.5, "confidence": 0.7,
                                   "legend": {"0": "a", "1": "b", "2": "c", "3": "d"},
                                   "probabilities": {"0": 0.1, "1": 0.1, "2": 0.1, "3": 0.7}}
    for name in {**escalation.ESCALATION_QUESTIONS, **escalation.SAFETY_QUESTIONS}:
        answers[name] = {"type": "noul", "noul": human if name == "esc_human_request" else 0.02}
    return {"model": "jev-2026", "answers": answers, "usage": {"input_tokens": 100, "output_tokens": 20}}


def _client(handler, **kw):
    return JevClient(_settings(**kw), http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_jev_success_uses_documented_format():
    seen = {}

    def handler(request):
        seen["url"], seen["body"], seen["auth"] = str(request.url), json.loads(request.content), \
            request.headers["authorization"]
        return httpx.Response(200, json=_answers())

    result = await _client(handler).decide("Latest customer message: price?", _questions())
    assert seen["url"] == "https://api.typesafe.ai/v1/systemone" and seen["auth"] == "Bearer tk"
    body = seen["body"]
    assert body["model"] == "jev-latest" and body["state"].startswith("Latest customer")
    assert body["questions"]["intent"]["type"] == "choice" and "PRICE_ENQUIRY" in body["questions"]["intent"]["criteria"]
    assert body["questions"]["lead_urgency"]["type"] == "score"
    assert body["questions"]["esc_human_request"]["type"] == "noul"
    assert result.response.answers["intent"].choice == "PRICE_ENQUIRY"


async def test_decision_engine_with_jev():
    engine = DecisionEngine(_client(lambda r: httpx.Response(200, json=_answers())))
    bundle = await engine.decide("hair patch price?", [], RS)
    assert bundle.provider == "jev" and bundle.intent.intent == Intent.PRICE_ENQUIRY
    assert bundle.lead.score >= 60 and bundle.lead.band == "HOT"
    assert bundle.escalation.escalate is False and bundle.error is None


async def test_jev_escalation_probability():
    engine = DecisionEngine(_client(lambda r: httpx.Response(200, json=_answers("OTHER", 0.9, human=0.95))))
    bundle = await engine.decide("pls call", [], RS)
    assert bundle.escalation.escalate and "human_request" in bundle.escalation.reasons


async def test_malformed_response_raises_and_engine_falls_back():
    bad = lambda r: httpx.Response(200, json={"answers": {"intent": {"type": "choice"}}})  # noqa: E731
    with pytest.raises(ProviderError) as exc:
        await _client(bad).decide("x", _questions())
    assert exc.value.code == "invalid_response"
    bundle = await DecisionEngine(_client(bad)).decide("what is the price?", [], RS)
    assert bundle.provider == "fallback" and bundle.error == "invalid_response"
    assert bundle.intent.intent == Intent.PRICE_ENQUIRY


async def test_unknown_choice_label_rejected():
    data = _answers()
    data["answers"]["intent"]["choice"] = "BUY_CAR"
    with pytest.raises(ProviderError):
        await _client(lambda r: httpx.Response(200, json=data)).decide("x", _questions())


async def test_missing_answer_rejected():
    data = _answers()
    del data["answers"]["safety_spam"]
    with pytest.raises(ProviderError):
        await _client(lambda r: httpx.Response(200, json=data)).decide("x", _questions())


async def test_timeout_falls_back():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    bundle = await DecisionEngine(_client(handler)).decide("I want to book an appointment", [], RS)
    assert bundle.provider == "fallback" and bundle.error == "timeout"
    assert bundle.intent.intent == Intent.APPOINTMENT_REQUEST


async def test_rate_limit_then_success():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, json={}) if len(calls) == 1 else httpx.Response(200, json=_answers())

    result = await _client(handler).decide("x", _questions())
    assert len(calls) == 2 and result.response.model == "jev-2026"


async def test_disabled_jev_uses_fallback_without_calls():
    calls = []
    client = JevClient(_settings(jev_enabled=False),
                       http_client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: calls.append(1))))
    bundle = await DecisionEngine(client).decide("hello", [], RS)
    assert bundle.provider == "fallback" and calls == []
    with pytest.raises(ProviderError):
        await client.decide("x", _questions())


def test_low_confidence_reconciled_with_heuristic():
    from app.schemas.ai import IntentDecision

    jev = IntentDecision(intent=Intent.OTHER, confidence=0.2, provider="jev")
    heur = intent_classifier.fallback_classify("what is the cost of a wig")
    assert intent_classifier.reconcile(jev, heur, 0.4).intent == Intent.PRICE_ENQUIRY
