"""Conversational LLM providers over the OpenAI-compatible Chat Completions interface.

Supported (select with LLM_PROVIDER):
  * nvidia -> NVIDIA NIM `{NVIDIA_BASE_URL}/chat/completions` (default model
              minimaxai/minimax-m3.1-flash; Mistral Large 4 optional)
  * groq   -> Groq Cloud `{GROQ_BASE_URL}/chat/completions` (GROQ_MODEL must be set)
  * mock   -> offline deterministic client (dev/test only)

Both remote providers document an OpenAI-compatible API, so one httpx implementation gives
uniform retries (bounded, exponential backoff + jitter), 429 handling, timeouts and test
mocking. The configured model is validated against `GET {base}/models` by `health_check()`.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from dataclasses import dataclass
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.core import metrics
from app.core.config import Settings
from app.core.exceptions import ProviderError
from app.core.logging import get_logger
from app.schemas.ai import GeneratedReply
from app.utils.retry import (
    ConcurrencyLimiter,
    QueueTimeout,
    backoff_delay,
    parse_retry_after,
    rate_limit_wait,
)

logger = get_logger(__name__)
T = TypeVar("T", bound=BaseModel)
ChatMessages = list[dict[str, str]]


class LLMProvider(Protocol):
    name: str
    model: str | None

    async def generate_reply(self, messages: ChatMessages) -> GeneratedReply: ...
    async def generate_structured_response(self, messages: ChatMessages, schema: type[T]) -> T: ...
    async def summarize_conversation(self, history: ChatMessages) -> str: ...
    async def generate_followup_message(self, context: str) -> str: ...
    async def health_check(self) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    name: str
    api_key: str
    model: str
    base_url: str
    temperature: float
    max_tokens: int
    timeout_seconds: float
    max_retries: int  # retry budget for 5xx / provider outages
    extra_body: tuple[tuple[str, str], ...] = ()
    rate_limit_retries: int = 2  # retry budget for HTTP 429
    timeout_retries: int = 1  # retry budget for timeouts / connection errors
    max_retry_wait_seconds: float = 20.0  # cap on total backoff sleep per request
    max_concurrency: int = 4
    queue_timeout_seconds: float = 30.0


def provider_config(settings: Settings, provider: str | None = None) -> ProviderConfig:
    provider = provider or settings.llm_provider
    common: dict[str, Any] = {
        "rate_limit_retries": settings.llm_rate_limit_retries,
        "timeout_retries": settings.llm_timeout_retries,
        "max_retry_wait_seconds": settings.llm_max_retry_wait_seconds,
        "max_concurrency": settings.llm_max_concurrency,
        "queue_timeout_seconds": settings.llm_queue_timeout_seconds,
    }
    if provider == "nvidia":
        if not settings.nvidia_configured:
            raise RuntimeError("NVIDIA_API_KEY and NVIDIA_MODEL are required")
        return ProviderConfig("nvidia", settings.nvidia_api_key or "", settings.nvidia_model or "",
                              settings.nvidia_base_url, settings.nvidia_temperature, settings.nvidia_max_tokens,
                              settings.nvidia_timeout_seconds, settings.nvidia_max_retries,
                              (("reasoning_effort", settings.nvidia_reasoning_effort),)
                              if settings.nvidia_reasoning_effort else (), **common)
    if provider == "groq":
        if not settings.groq_configured:
            raise RuntimeError("GROQ_API_KEY and GROQ_MODEL are required")
        return ProviderConfig("groq", settings.groq_api_key or "", settings.groq_model or "",
                              settings.groq_base_url, settings.groq_temperature, settings.groq_max_tokens,
                              settings.groq_timeout_seconds, settings.groq_max_retries,
                              (("reasoning_effort", settings.groq_reasoning_effort),)
                              if settings.groq_reasoning_effort else (), **common)
    raise RuntimeError(f"Unsupported LLM provider {provider}")


class OpenAICompatibleChatClient:
    """Rate-limit aware client.

    * Concurrency: at most `max_concurrency` requests in flight per process; others wait up
      to `queue_timeout_seconds` for a slot, then fail with code `queue_timeout`.
    * Separate retry budgets: 429 (`rate_limit_retries`), 5xx (`max_retries`), timeouts /
      connection errors (`timeout_retries`). Non-retryable 4xx fail immediately.
    * 429 waits honour Retry-After (seconds or HTTP-date) and x-ratelimit-reset-* headers,
      otherwise exponential backoff with full jitter.
    * Total backoff per request is capped by `max_retry_wait_seconds`; if the provider asks
      for a longer wait we fail fast and the orchestrator sends the safe fallback.
    Every failure raises ProviderError with a specific code, attempts and waited_seconds.
    """

    def __init__(self, config: ProviderConfig, http_client: httpx.AsyncClient | None = None,
                 max_concurrency: int | None = None) -> None:
        self.config = config
        self.limiter = ConcurrencyLimiter(max_concurrency or config.max_concurrency, config.queue_timeout_seconds)
        self.name = config.name
        self.model: str | None = config.model
        self._client = http_client
        self.base = config.base_url.rstrip("/")

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.config.timeout_seconds)
        return self._client

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.config.api_key}", "Accept": "application/json"}

    def _fail(self, code: str, message: str, *, retryable: bool, attempts: int, waited: float,
              status_code: int | None = None) -> ProviderError:
        metrics.inc("provider_failures", {"provider": self.name, "code": code})
        logger.warning("llm_provider_failure", extra={"provider": self.name, "code": code, "attempts": attempts,
                                                      "waited_seconds": round(waited, 2), "http_status": status_code})
        return ProviderError(self.name, message, retryable=retryable, code=code, status_code=status_code,
                             attempts=attempts, waited_seconds=round(waited, 2))

    async def _chat(self, messages: ChatMessages, *, json_mode: bool = False,
                    max_tokens: int | None = None, temperature: float | None = None) -> GeneratedReply:
        try:
            async with self.limiter.slot() as queued:
                if queued > 0.05:
                    metrics.observe_ms("llm_queue_wait", queued * 1000, {"provider": self.name})
                return await self._chat_once(messages, json_mode=json_mode, max_tokens=max_tokens,
                                             temperature=temperature, queued=queued)
        except QueueTimeout:
            raise self._fail("queue_timeout", "no free concurrency slot", retryable=True, attempts=0,
                             waited=self.config.queue_timeout_seconds) from None

    async def _sleep_or_fail(self, delay: float, waited: float, code: str, attempts: int,
                             status_code: int | None) -> float:
        """Sleep `delay` unless it would exceed the total wait cap; returns the new waited total."""
        if waited + delay > self.config.max_retry_wait_seconds:
            raise self._fail(code, f"{code}; next wait {delay:.1f}s exceeds cap", retryable=True,
                             attempts=attempts, waited=waited, status_code=status_code)
        await asyncio.sleep(delay)
        return waited + delay

    async def _chat_once(self, messages: ChatMessages, *, json_mode: bool, max_tokens: int | None,
                         temperature: float | None, queued: float = 0.0) -> GeneratedReply:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.config.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.config.max_tokens,
        }
        payload.update(dict(self.config.extra_body))
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        provider = self.name
        budgets = {"rate_limited": self.config.rate_limit_retries, "provider_unavailable": self.config.max_retries,
                   "timeout": self.config.timeout_retries, "network_error": self.config.timeout_retries}
        used = dict.fromkeys(budgets, 0)
        attempts, waited = 0, queued
        while True:
            attempts += 1
            start = time.perf_counter()
            try:
                response = await self._http().post(f"{self.base}/chat/completions", json=payload, headers=self._headers)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                code = "timeout" if isinstance(exc, httpx.TimeoutException) else "network_error"
                metrics.inc("llm_requests", {"provider": provider, "outcome": code})
                if used[code] >= budgets[code]:
                    raise self._fail(code, f"{code}: {type(exc).__name__}", retryable=True,
                                     attempts=attempts, waited=waited) from exc
                used[code] += 1
                waited = await self._sleep_or_fail(backoff_delay(used[code] - 1), waited, code, attempts, None)
                continue
            latency = int((time.perf_counter() - start) * 1000)
            metrics.observe_ms("llm_latency", latency, {"provider": provider})
            status = response.status_code
            if status == 429 or status >= 500:
                code = "rate_limited" if status == 429 else "provider_unavailable"
                metrics.inc("llm_requests", {"provider": provider, "outcome": f"http_{status}"})
                if used[code] >= budgets[code]:
                    raise self._fail(code, code, retryable=True, attempts=attempts, waited=waited, status_code=status)
                used[code] += 1
                hinted = (rate_limit_wait(response.headers) if status == 429
                          else parse_retry_after(response.headers.get("retry-after")))
                if hinted is not None:
                    delay = hinted + random.uniform(0, 0.25)  # small jitter so a burst does not re-collide
                    metrics.inc("llm_rate_limit_hint_honoured", {"provider": provider})
                else:
                    delay = backoff_delay(used[code] - 1, base=1.0 if status == 429 else 0.5, cap=8.0)
                logger.info("llm_retry", extra={"provider": provider, "http_status": status, "attempt": attempts,
                                                "delay_seconds": round(delay, 2), "hinted": hinted is not None})
                waited = await self._sleep_or_fail(delay, waited, code, attempts, status)
                continue
            if not response.is_success:
                metrics.inc("llm_requests", {"provider": provider, "outcome": f"http_{status}"})
                code = {401: "auth_failed", 403: "auth_failed", 404: "model_not_found"}.get(status, f"http_{status}")
                raise self._fail(code, code, retryable=False, attempts=attempts, waited=waited, status_code=status)
            try:
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                usage = data.get("usage") or {}
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                metrics.inc("llm_requests", {"provider": provider, "outcome": "invalid_response"})
                raise self._fail("invalid_response", "invalid response shape", retryable=False,
                                 attempts=attempts, waited=waited) from exc
            if not isinstance(content, str) or not content.strip():
                raise self._fail("empty_response", "empty completion", retryable=False,
                                 attempts=attempts, waited=waited)
            metrics.inc("llm_requests", {"provider": provider, "outcome": "ok"})
            return GeneratedReply(
                text=content.strip()[:4096],
                model=data.get("model") or self.model,
                input_tokens=usage.get("prompt_tokens"),
                output_tokens=usage.get("completion_tokens"),
                latency_ms=latency,
                provider=self.name,
            )

    async def generate_reply(self, messages: ChatMessages) -> GeneratedReply:
        return await self._chat(messages)

    async def generate_structured_response(self, messages: ChatMessages, schema: type[T]) -> T:
        instruction = {
            "role": "system",
            "content": "Respond ONLY with a JSON object matching this JSON schema: "
            + json.dumps(schema.model_json_schema()),
        }
        reply = await self._chat([*messages, instruction], json_mode=True, temperature=0)
        try:
            return schema.model_validate_json(reply.text)
        except ValidationError as exc:
            raise ProviderError(self.name, "structured output failed validation", code="invalid_structured_output") from exc

    async def summarize_conversation(self, history: ChatMessages) -> str:
        transcript = "\n".join(f"{m['role']}: {m['content']}" for m in history)[-6000:]
        reply = await self._chat(
            [
                {"role": "system", "content": "Summarise this customer-support conversation for staff in <=5 "
                 "bullet points: what the customer wants, service, branch, open questions. No phone numbers."},
                {"role": "user", "content": transcript},
            ],
            max_tokens=300, temperature=0,
        )
        return reply.text

    async def generate_followup_message(self, context: str) -> str:
        reply = await self._chat(
            [
                {"role": "system", "content": "Write one short, polite WhatsApp follow-up from Hair 2 Hair Studio "
                 "in a friendly Telugu-English mix (Telugu in English letters with common English words), "
                 "unless the context names another language. Do not mention prices, hours, offers or guarantees."},
                {"role": "user", "content": context[:2000]},
            ],
            max_tokens=200,
        )
        return reply.text

    async def list_models(self) -> list[str]:
        response = await self._http().get(f"{self.base}/models", headers=self._headers)
        if not response.is_success:
            raise ProviderError(self.name, f"models endpoint http_{response.status_code}", status_code=response.status_code)
        return [str(m["id"]) for m in response.json().get("data", []) if isinstance(m, dict) and m.get("id")]

    async def health_check(self) -> dict[str, Any]:
        try:
            models = await self.list_models()
        except (ProviderError, httpx.HTTPError, ValueError) as exc:
            return {"ok": False, "provider": self.name, "model": self.model, "error": type(exc).__name__}
        available = self.model in models
        return {
            "ok": available,
            "provider": self.name,
            "model": self.model,
            "model_available": available,
            **({} if available else {"error": "configured model not available to this account"}),
        }


class MockLLMClient:
    """Deterministic offline LLM used when Groq is not configured (dev/test).

    It produces a safe generic reply; it never invents facts. Tests can set `next_reply`
    or `fail_with` to simulate provider behaviour.
    """

    name = "mock"
    model: str | None = "mock-llm"

    def __init__(self) -> None:
        self.next_reply: str | None = None
        self.fail_with: ProviderError | None = None
        self.calls: list[ChatMessages] = []

    async def generate_reply(self, messages: ChatMessages) -> GeneratedReply:
        self.calls.append(messages)
        if self.fail_with is not None:
            raise self.fail_with
        if self.next_reply is not None:
            text, self.next_reply = self.next_reply, None
        else:
            text = (
                "Thank you for contacting Hair 2 Hair Studio. I'd be happy to help. "
                "Could you tell me which service you are interested in and which branch you prefer "
                "(Khammam or Dilsukhnagar, Hyderabad)? We also offer a free consultation."
            )
        return GeneratedReply(text=text, model=self.model, latency_ms=1, provider=self.name)

    async def generate_structured_response(self, messages: ChatMessages, schema: type[T]) -> T:
        return schema.model_validate({"summary": "Mock summary"} if "summary" in schema.model_fields else {})

    async def summarize_conversation(self, history: ChatMessages) -> str:
        return f"Mock summary of {len(history)} messages."

    async def generate_followup_message(self, context: str) -> str:
        return ("Namaskaram! Hair 2 Hair Studio nundi message chestunnam. Mee hair solution gurinchi "
                "emaina questions unte cheppandi, we are happy to help.")

    async def health_check(self) -> dict[str, Any]:
        return {"ok": True, "provider": self.name, "model": self.model, "mock": True}


class GroqClient(OpenAICompatibleChatClient):
    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        super().__init__(provider_config(settings, "groq"), http_client)


class NvidiaClient(OpenAICompatibleChatClient):
    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        super().__init__(provider_config(settings, "nvidia"), http_client)


def build_llm_provider(settings: Settings) -> LLMProvider:
    if settings.use_llm_mock:
        return MockLLMClient()
    if settings.llm_provider == "groq":
        return GroqClient(settings)
    return NvidiaClient(settings)
