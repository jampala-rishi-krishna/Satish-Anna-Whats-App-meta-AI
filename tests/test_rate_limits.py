"""Provider rate-limit handling: Retry-After / reset headers, wait caps, retry budgets,
bounded concurrency with a queue timeout, loop safety, and failure codes."""

import asyncio
import email.utils
import time

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import ProviderError
from app.services.ai import groq_client as llm_module
from app.services.ai import jev_client as jev_module
from app.services.ai.decision_engine import DecisionEngine
from app.services.ai.groq_client import NvidiaClient
from app.services.ai.jev_client import JevClient
from app.services.ai.settings_store import RuntimeSettings
from app.utils.retry import ConcurrencyLimiter, QueueTimeout, parse_duration, parse_retry_after, rate_limit_wait

RS = RuntimeSettings(ai_auto_reply_enabled=True, intent_confidence_threshold=0.4,
                     escalation_probability_threshold=0.6, safety_block_threshold=0.7,
                     takeover_on_business_app_reply=True, human_takeover_auto_release_minutes=0)
OK = {"model": "m", "choices": [{"message": {"content": "Namaskaram!"}}], "usage": {}}


@pytest.fixture
def sleeps(monkeypatch):
    """Record requested sleeps instead of waiting."""
    recorded: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay, *a, **k):
        recorded.append(delay)
        await real_sleep(0)

    monkeypatch.setattr(llm_module.asyncio, "sleep", fake_sleep)
    return recorded


def _settings(**kw):
    base = dict(nvidia_api_key="nk", nvidia_model="minimaxai/minimax-m3.1-flash", nvidia_max_retries=2,
                llm_rate_limit_retries=2, llm_timeout_retries=1, llm_max_retry_wait_seconds=20,
                llm_max_concurrency=4, llm_queue_timeout_seconds=30, typesafe_api_key="tk", jev_enabled=True,
                jev_max_retries=2, jev_max_retry_wait_seconds=3)
    base.update(kw)
    return Settings(_env_file=None, **base)


def _nvidia(handler, **kw):
    return NvidiaClient(_settings(**kw), http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def _seq(*responses):
    calls = []

    def handler(request):
        calls.append(request)
        r = responses[min(len(calls) - 1, len(responses) - 1)]
        if isinstance(r, Exception):
            raise r
        return r

    return handler, calls


# --- header parsing ----------------------------------------------------------------------
def test_parse_retry_after_seconds_and_http_date():
    assert parse_retry_after("3") == 3.0
    assert parse_retry_after(" 0.5 ") == 0.5
    future = email.utils.formatdate(time.time() + 30, usegmt=True)
    assert 25 <= parse_retry_after(future) <= 31
    assert parse_retry_after(email.utils.formatdate(time.time() - 60, usegmt=True)) == 0.0
    assert parse_retry_after("soon") is None and parse_retry_after(None) is None


def test_parse_duration_formats():
    assert parse_duration("7.66s") == pytest.approx(7.66)
    assert parse_duration("2m59.56s") == pytest.approx(179.56)
    assert parse_duration("120ms") == pytest.approx(0.12)
    assert parse_duration("1h2m") == pytest.approx(3720)
    assert parse_duration("12") == 12
    assert 9 <= parse_duration(str(int(time.time()) + 10)) <= 11  # epoch reset
    assert parse_duration("garbage") is None


def test_rate_limit_wait_prefers_retry_after_then_largest_reset():
    assert rate_limit_wait({"Retry-After": "4", "x-ratelimit-reset-requests": "9s"}) == 4
    assert rate_limit_wait({"x-ratelimit-reset-requests": "1.5s", "x-ratelimit-reset-tokens": "6s"}) == 6
    assert rate_limit_wait({}) is None


# --- LLM retry behaviour ------------------------------------------------------------------
async def test_retry_after_header_is_honoured(sleeps):
    handler, calls = _seq(httpx.Response(429, headers={"retry-after": "2"}), httpx.Response(200, json=OK))
    reply = await _nvidia(handler).generate_reply([{"role": "user", "content": "hi"}])
    assert reply.text == "Namaskaram!" and len(calls) == 2
    assert 2.0 <= sleeps[0] <= 2.25  # provider hint + small jitter


async def test_ratelimit_reset_header_is_honoured(sleeps):
    handler, calls = _seq(httpx.Response(429, headers={"x-ratelimit-reset-requests": "1.5s"}),
                          httpx.Response(200, json=OK))
    await _nvidia(handler).generate_reply([])
    assert 1.5 <= sleeps[0] <= 1.75 and len(calls) == 2


async def test_wait_cap_fails_fast_instead_of_waiting_minutes(sleeps):
    handler, calls = _seq(httpx.Response(429, headers={"retry-after": "120"}))
    with pytest.raises(ProviderError) as exc:
        await _nvidia(handler, llm_max_retry_wait_seconds=20).generate_reply([])
    assert exc.value.code == "rate_limited" and exc.value.attempts == 1
    assert len(calls) == 1 and sleeps == []


async def test_rate_limit_budget_exhausted_records_attempts_and_wait(sleeps):
    handler, calls = _seq(httpx.Response(429, headers={"retry-after": "1"}))
    with pytest.raises(ProviderError) as exc:
        await _nvidia(handler, llm_rate_limit_retries=2).generate_reply([])
    assert exc.value.code == "rate_limited" and exc.value.retryable
    assert exc.value.attempts == 3 and len(calls) == 3
    assert 2.0 <= exc.value.waited_seconds <= 2.6


async def test_separate_budgets_for_5xx_and_timeouts(sleeps):
    handler, calls = _seq(httpx.Response(503), httpx.Response(502), httpx.Response(200, json=OK))
    assert (await _nvidia(handler, nvidia_max_retries=2).generate_reply([])).text == "Namaskaram!"
    assert len(calls) == 3

    handler, calls = _seq(httpx.ReadTimeout("slow"))
    with pytest.raises(ProviderError) as exc:
        await _nvidia(handler, llm_timeout_retries=1).generate_reply([])
    assert exc.value.code == "timeout" and exc.value.attempts == 2

    handler, calls = _seq(httpx.Response(429), httpx.ReadTimeout("slow"), httpx.Response(200, json=OK))
    assert (await _nvidia(handler, llm_rate_limit_retries=1, llm_timeout_retries=1).generate_reply([])).text
    assert len(calls) == 3  # one 429 retry + one timeout retry, from separate budgets


@pytest.mark.parametrize(("response", "code"), [
    (httpx.Response(401), "auth_failed"),
    (httpx.Response(403), "auth_failed"),
    (httpx.Response(404), "model_not_found"),
    (httpx.Response(200, json={"choices": [{"message": {"content": None}}]}), "empty_response"),
    (httpx.Response(200, json={"nope": 1}), "invalid_response"),
])
async def test_specific_failure_codes_without_retry(sleeps, response, code):
    handler, calls = _seq(response)
    with pytest.raises(ProviderError) as exc:
        await _nvidia(handler).generate_reply([])
    assert exc.value.code == code and len(calls) == 1 and not exc.value.retryable


# --- concurrency + queue --------------------------------------------------------------------
async def test_concurrency_is_bounded():
    in_flight = {"now": 0, "max": 0}

    async def handler(request):
        in_flight["now"] += 1
        in_flight["max"] = max(in_flight["max"], in_flight["now"])
        await asyncio.sleep(0.02)
        in_flight["now"] -= 1
        return httpx.Response(200, json=OK)

    client = _nvidia(handler, llm_max_concurrency=2)
    replies = await asyncio.gather(*[client.generate_reply([]) for _ in range(6)])
    assert len(replies) == 6 and in_flight["max"] == 2


async def test_queue_timeout_when_no_slot_frees_up():
    gate = asyncio.Event()

    async def handler(request):
        await gate.wait()
        return httpx.Response(200, json=OK)

    client = _nvidia(handler, llm_max_concurrency=1, llm_queue_timeout_seconds=0.05)
    first = asyncio.create_task(client.generate_reply([]))
    await asyncio.sleep(0.01)
    with pytest.raises(ProviderError) as exc:
        await client.generate_reply([])
    assert exc.value.code == "queue_timeout" and exc.value.attempts == 0
    gate.set()
    assert (await first).text == "Namaskaram!"


def test_limiter_is_safe_across_event_loops():
    limiter = ConcurrencyLimiter(1, queue_timeout_seconds=1)

    async def use():
        async with limiter.slot() as waited:
            return waited

    assert asyncio.run(use()) >= 0
    assert asyncio.run(use()) >= 0  # a second loop gets its own semaphore, no RuntimeError


async def test_limiter_raises_queue_timeout():
    limiter = ConcurrencyLimiter(1, queue_timeout_seconds=0.02)
    async with limiter.slot():
        with pytest.raises(QueueTimeout):
            async with limiter.slot():
                pass


# --- Jev ------------------------------------------------------------------------------------
def _jev(handler, **kw):
    return JevClient(_settings(**kw), http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_jev_rate_limit_respects_retry_after_within_cap(monkeypatch):
    recorded = []

    async def fake_sleep(delay, *a, **k):
        recorded.append(delay)

    monkeypatch.setattr(jev_module.asyncio, "sleep", fake_sleep)
    handler, calls = _seq(httpx.Response(429, headers={"retry-after": "10"}))
    engine = DecisionEngine(_jev(handler, jev_max_retry_wait_seconds=3))
    bundle = await engine.decide("hair patch price?", [], RS)
    assert bundle.provider == "fallback" and bundle.error == "rate_limited"
    assert len(calls) == 1 and recorded == []  # 10 s hint exceeds the 3 s cap: fall back immediately


async def test_jev_queue_timeout_falls_back():
    gate = asyncio.Event()

    async def handler(request):
        await gate.wait()
        return httpx.Response(500)

    client = _jev(handler, jev_max_concurrency=1, jev_queue_timeout_seconds=0.05)
    blocker = asyncio.create_task(DecisionEngine(client).decide("hi", [], RS))
    await asyncio.sleep(0.01)
    bundle = await DecisionEngine(client).decide("price entha?", [], RS)
    assert bundle.provider == "fallback" and bundle.error == "queue_timeout"
    assert bundle.intent.intent.value == "PRICE_ENQUIRY"  # deterministic rules still classify
    gate.set()
    await blocker
