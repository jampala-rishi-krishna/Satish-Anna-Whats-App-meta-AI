"""TypeSafe Jev structured-decision client.

Official endpoint: POST {JEV_BASE_URL}/v1/systemone (default https://api.typesafe.ai).
Request:  {"model": "jev-latest", "state": <content>, "questions": {<name>: <question>}}
Question types used here:
  choice -> {"type": "choice", "instructions": str, "criteria": {label: description}}
  score  -> {"type": "score",  "instructions": str, "criteria": [level0, level1, ...]}
  noul   -> {"type": "noul",   "instructions": str, "criteria": {"true": str, "false": str}}
Response: {"model": str, "answers": {<name>: <answer>}, "usage": {...}}
  choice -> {"type": "choice", "choice": label, "confidence": 0-1, "probabilities": {...}}
  score  -> {"type": "score", "score": float, "confidence": 0-1, "legend": {...}, "probabilities": {...}}
  noul   -> {"type": "noul", "noul": 0-1}

All answers are validated; any malformed answer raises ProviderError so callers fall back.
"""

from __future__ import annotations

import asyncio
import time
from typing import Annotated, Any, Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core import metrics
from app.core.config import Settings
from app.core.exceptions import ProviderError
from app.core.logging import get_logger
from app.utils.retry import ConcurrencyLimiter, QueueTimeout, backoff_delay, rate_limit_wait

logger = get_logger(__name__)


# --- Typed request models ---------------------------------------------------------------
class ChoiceQuestion(BaseModel):
    type: Literal["choice"] = "choice"
    instructions: str
    criteria: dict[str, str] = Field(min_length=1, max_length=255)


class ScoreQuestion(BaseModel):
    type: Literal["score"] = "score"
    instructions: str
    criteria: list[str] = Field(min_length=1, max_length=10)


class NoulQuestion(BaseModel):
    type: Literal["noul"] = "noul"
    instructions: str
    criteria: dict[str, str] | None = None


Question = Annotated[ChoiceQuestion | ScoreQuestion | NoulQuestion, Field(discriminator="type")]


class JevRequest(BaseModel):
    model: str
    state: str | dict[str, Any] | list[Any]
    questions: dict[str, Question] = Field(min_length=1)


# --- Typed response models ----------------------------------------------------------------
class ChoiceAnswer(BaseModel):
    type: Literal["choice"]
    choice: str
    confidence: float = Field(ge=0, le=1)
    probabilities: dict[str, float]


class ScoreAnswer(BaseModel):
    type: Literal["score"]
    score: float = Field(ge=0)
    confidence: float = Field(ge=0, le=1)
    legend: dict[str, str] = Field(default_factory=dict)
    probabilities: dict[str, float] = Field(default_factory=dict)


class NoulAnswer(BaseModel):
    type: Literal["noul"]
    noul: float = Field(ge=0, le=1)


Answer = Annotated[ChoiceAnswer | ScoreAnswer | NoulAnswer, Field(discriminator="type")]


class JevUsage(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None


class JevResponse(BaseModel):
    model: str
    answers: dict[str, Answer]
    usage: JevUsage = Field(default_factory=JevUsage)


class JevResult(BaseModel):
    response: JevResponse
    latency_ms: int


class JevClient:
    """Jev client with bounded concurrency (JEV_MAX_CONCURRENCY), a short queue wait
    (JEV_QUEUE_TIMEOUT_SECONDS), Retry-After / x-ratelimit-reset aware 429 handling and a cap on
    total backoff (JEV_MAX_RETRY_WAIT_SECONDS). Any failure raises ProviderError so the decision
    engine falls back to deterministic rules; Jev never blocks a reply for long."""

    name = "jev"

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._client = http_client
        self.base = settings.jev_base_url.rstrip("/")
        self.limiter = ConcurrencyLimiter(settings.jev_max_concurrency, settings.jev_queue_timeout_seconds)

    @property
    def enabled(self) -> bool:
        return self.settings.jev_configured

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.settings.jev_timeout_seconds)
        return self._client

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.settings.typesafe_api_key}"}

    def _fail(self, code: str, message: str, *, retryable: bool = False, attempts: int = 1, waited: float = 0.0,
              status_code: int | None = None) -> ProviderError:
        metrics.inc("provider_failures", {"provider": self.name, "code": code})
        logger.warning("jev_provider_failure", extra={"code": code, "attempts": attempts,
                                                      "waited_seconds": round(waited, 2), "http_status": status_code})
        return ProviderError(self.name, message, retryable=retryable, code=code, status_code=status_code,
                             attempts=attempts, waited_seconds=round(waited, 2))

    async def decide(self, state: str | dict[str, Any], questions: dict[str, Question]) -> JevResult:
        if not self.enabled:
            raise ProviderError("jev", "Jev disabled or TYPESAFE_API_KEY missing", code="not_configured")
        request = JevRequest(model=self.settings.jev_model, state=state, questions=questions)
        body = request.model_dump(mode="json", exclude_none=True)
        try:
            async with self.limiter.slot() as queued:
                return await self._decide_once(body, questions, queued)
        except QueueTimeout:
            raise self._fail("queue_timeout", "no free Jev slot", retryable=True, attempts=0,
                             waited=self.settings.jev_queue_timeout_seconds) from None

    async def _decide_once(self, body: dict[str, Any], questions: dict[str, Question], queued: float) -> JevResult:
        retries = self.settings.jev_max_retries
        cap = self.settings.jev_max_retry_wait_seconds
        attempts, waited = 0, queued
        while True:
            attempts += 1
            start = time.perf_counter()
            try:
                response = await self._http().post(f"{self.base}/v1/systemone", json=body, headers=self._headers)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                code = "timeout" if isinstance(exc, httpx.TimeoutException) else "network_error"
                metrics.inc("jev_requests", {"outcome": code})
                delay = backoff_delay(attempts - 1, base=0.25, cap=2)
                if attempts > retries or waited + delay > cap:
                    raise self._fail(code, code, retryable=True, attempts=attempts, waited=waited) from exc
                await asyncio.sleep(delay)
                waited += delay
                continue
            latency = int((time.perf_counter() - start) * 1000)
            metrics.observe_ms("jev_latency", latency)
            status = response.status_code
            if status == 429 or status >= 500:
                metrics.inc("jev_requests", {"outcome": f"http_{status}"})
                code = "rate_limited" if status == 429 else "provider_unavailable"
                hinted = rate_limit_wait(response.headers)
                # Honour the provider's hint exactly; if it exceeds our wait cap we fall back now.
                delay = hinted if hinted is not None else backoff_delay(attempts - 1, base=0.25, cap=2)
                if attempts > retries or waited + delay > cap:
                    raise self._fail(code, code, retryable=True, attempts=attempts, waited=waited, status_code=status)
                await asyncio.sleep(delay)
                waited += delay
                continue
            if not response.is_success:
                metrics.inc("jev_requests", {"outcome": f"http_{status}"})
                code = "auth_failed" if status in (401, 403) else f"http_{status}"
                raise self._fail(code, code, attempts=attempts, waited=waited, status_code=status)
            try:
                parsed = JevResponse.model_validate(response.json())
            except (ValueError, ValidationError) as exc:
                metrics.inc("jev_requests", {"outcome": "invalid_response"})
                raise self._fail("invalid_response", "malformed response", attempts=attempts, waited=waited) from exc
            missing = set(questions) - set(parsed.answers)
            if missing:
                raise self._fail("invalid_response", f"missing answers: {sorted(missing)}", attempts=attempts)
            for qname, question in questions.items():
                answer = parsed.answers[qname]
                if answer.type != question.type:
                    raise self._fail("invalid_response", f"answer type mismatch for {qname}", attempts=attempts)
                if isinstance(answer, ChoiceAnswer) and isinstance(question, ChoiceQuestion) \
                        and answer.choice not in question.criteria:
                    raise self._fail("invalid_response", f"unknown choice for {qname}", attempts=attempts)
            metrics.inc("jev_requests", {"outcome": "ok"})
            return JevResult(response=parsed, latency_ms=latency)

    async def health_check(self) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "provider": self.name, "configured": False,
                    "note": "Jev disabled; deterministic fallback rules are used"}
        try:
            response = await self._http().get(f"{self.base}/v1/models", headers=self._headers)
            ok = response.is_success
            models = [m.get("id") or m.get("name") for m in (response.json().get("data") or [])] if ok else []
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            return {"ok": False, "provider": self.name, "configured": True, "error": type(exc).__name__}
        return {"ok": ok, "provider": self.name, "configured": True, "model": self.settings.jev_model,
                "models": models[:20]}
