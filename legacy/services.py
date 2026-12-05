"""Provider adapters. All outbound calls are bounded and optional."""

import asyncio
import hashlib
import hmac
from typing import Any

import httpx

from app.core.config import Settings


class NvidiaMistralClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def generate_reply(self, messages: list[dict[str, str]]) -> str:
        if not self.settings.nvidia_api_key:
            return "Thanks for contacting Hair 2 Hair Studio. Would you like a free consultation?"
        payload = {
            "model": self.settings.nvidia_model,
            "messages": messages,
            "temperature": self.settings.llm_temperature,
            "max_tokens": self.settings.llm_max_tokens,
        }
        headers = {"Authorization": f"Bearer {self.settings.nvidia_api_key}"}
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                    response = await client.post(
                        f"{self.settings.nvidia_base_url.rstrip('/')}/chat/completions",
                        json=payload,
                        headers=headers,
                    )
                if response.status_code == 429 and attempt < 2:
                    await asyncio.sleep(0.5 * (2**attempt))
                    continue
                response.raise_for_status()
                return str(response.json()["choices"][0]["message"]["content"])
            except (httpx.HTTPError, KeyError, IndexError, TypeError) as exc:
                if attempt == 2:
                    raise RuntimeError("LLM provider unavailable") from exc
                await asyncio.sleep(0.5 * (2**attempt))
        raise RuntimeError("LLM provider unavailable")

    async def health_check(self) -> bool:
        return bool(self.settings.nvidia_api_key)


class JevClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def classify_intent(self, message: str) -> dict[str, Any]:
        if not self.settings.jev_enabled or not self.settings.typesafe_api_key:
            return {"intent": self._fallback(message), "confidence": 0.4, "provider": "fallback"}
        headers = {"Authorization": f"Bearer {self.settings.typesafe_api_key}"}
        payload = {
            "model": self.settings.jev_model,
            "input": message,
            "type": "choice",
            "choices": [
                "GREETING",
                "PRICE_ENQUIRY",
                "CONSULTATION_REQUEST",
                "LOCATION_ENQUIRY",
                "HUMAN_REQUEST",
                "OTHER",
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.jev_timeout_seconds) as client:
                response = await client.post(
                    f"{self.settings.jev_base_url.rstrip('/')}/v1/systemone",
                    json=payload,
                    headers=headers,
                )
                response.raise_for_status()
            body = response.json()
            intent = body.get("choice") or body.get("result")
            if intent not in payload["choices"]:
                raise ValueError("Invalid Jev response")
            return {
                "intent": intent,
                "confidence": float(body.get("confidence", 0)),
                "provider": "jev",
            }
        except (httpx.HTTPError, ValueError, TypeError):
            return {"intent": self._fallback(message), "confidence": 0.4, "provider": "fallback"}

    @staticmethod
    def _fallback(message: str) -> str:
        text = message.lower()
        if any(word in text for word in ("price", "cost", "rate")):
            return "PRICE_ENQUIRY"
        if any(word in text for word in ("human", "person", "call me")):
            return "HUMAN_REQUEST"
        if any(word in text for word in ("consult", "appointment")):
            return "CONSULTATION_REQUEST"
        if any(word in text for word in ("hi", "hello", "namaste")):
            return "GREETING"
        return "OTHER"


def valid_signature(raw_body: bytes, signature: str | None, app_secret: str | None) -> bool:
    if not app_secret or not signature:
        return False
    expected = "sha256=" + hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
