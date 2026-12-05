"""LLM provider clients (Groq and NVIDIA share the OpenAI-compatible implementation)."""

import json

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import ProviderError
from app.schemas.ai import StructuredLeadSummary
from app.services.ai import groq_client as module
from app.services.ai.groq_client import GroqClient, MockLLMClient, NvidiaClient, build_llm_provider


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    monkeypatch.setattr(module, "backoff_delay", lambda *a, **k: 0)


def _settings(**kw):
    base = dict(groq_api_key="gk", groq_model="test-model", groq_max_retries=2,
                nvidia_api_key="nk", nvidia_model="mistralai/mistral-large-4-1t-a52b", nvidia_max_retries=2)
    base.update(kw)
    return Settings(_env_file=None, **base)


def _completion(text="Hello from H2H"):
    return {"model": "test-model", "choices": [{"message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def _groq(handler, **kw):
    return GroqClient(_settings(**kw), http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_groq_success():
    seen = {}

    def handler(request):
        seen["url"], seen["body"] = str(request.url), json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json=_completion())

    reply = await _groq(handler).generate_reply([{"role": "user", "content": "hi"}])
    assert reply.text == "Hello from H2H" and reply.input_tokens == 10 and reply.provider == "groq"
    assert seen["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert seen["body"]["model"] == "test-model" and seen["auth"] == "Bearer gk"


async def test_groq_rate_limit_then_success():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "0"}, json={"error": {"message": "rate"}})
        return httpx.Response(200, json=_completion("after retry"))

    reply = await _groq(handler).generate_reply([{"role": "user", "content": "hi"}])
    assert reply.text == "after retry" and len(calls) == 2


async def test_groq_rate_limit_exhausted():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, json={})

    with pytest.raises(ProviderError) as exc:
        await _groq(handler, groq_max_retries=2).generate_reply([{"role": "user", "content": "hi"}])
    assert exc.value.retryable and exc.value.code == "rate_limited" and len(calls) == 3


async def test_groq_malformed_response():
    with pytest.raises(ProviderError) as exc:
        await _groq(lambda r: httpx.Response(200, json={"unexpected": True})).generate_reply([])
    assert exc.value.code == "invalid_response"


async def test_auth_failure_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(401, json={})

    with pytest.raises(ProviderError) as exc:
        await _groq(handler).generate_reply([])
    assert exc.value.code == "auth_failed" and not exc.value.retryable and len(calls) == 1


async def test_structured_response_validated():
    payload = json.dumps({"summary": "Wants a patch", "service_interest": "Hair patches", "open_questions": []})
    client = _groq(lambda r: httpx.Response(200, json=_completion(payload)))
    result = await client.generate_structured_response([{"role": "user", "content": "x"}], StructuredLeadSummary)
    assert result.service_interest == "Hair patches"
    bad = _groq(lambda r: httpx.Response(200, json=_completion("not json")))
    with pytest.raises(ProviderError):
        await bad.generate_structured_response([], StructuredLeadSummary)


async def test_nvidia_client_uses_nim_endpoint():
    seen = {}

    def handler(request):
        seen["url"], seen["body"] = str(request.url), json.loads(request.content)
        return httpx.Response(200, json=_completion("namaskaram"))

    client = NvidiaClient(_settings(), http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    reply = await client.generate_reply([{"role": "user", "content": "hi"}])
    assert seen["url"] == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert seen["body"]["model"] == "mistralai/mistral-large-4-1t-a52b"
    assert reply.provider == "nvidia"


async def test_health_check_validates_model():
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "test-model"}, {"id": "other"}]})

    assert (await _groq(handler).health_check())["model_available"] is True
    assert (await _groq(handler, groq_model="gone").health_check())["ok"] is False


def test_provider_selection():
    assert isinstance(build_llm_provider(_settings(llm_provider="mock")), MockLLMClient)
    assert isinstance(build_llm_provider(_settings(llm_provider="groq")), GroqClient)
    assert isinstance(build_llm_provider(_settings(llm_provider="nvidia")), NvidiaClient)
    # missing key -> safe mock in development
    assert isinstance(build_llm_provider(_settings(llm_provider="nvidia", nvidia_api_key=None)), MockLLMClient)


def test_production_requires_llm_credentials():
    settings = Settings(_env_file=None, app_env="production", llm_provider="nvidia", nvidia_api_key=None)
    with pytest.raises(RuntimeError) as exc:
        settings.validate_runtime()
    assert "NVIDIA_API_KEY" in str(exc.value)
