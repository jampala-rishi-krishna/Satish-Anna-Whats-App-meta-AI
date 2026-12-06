"""Meta WhatsApp Cloud API (Graph API) client and an offline mock.

The real client is used only when META_ACCESS_TOKEN and META_PHONE_NUMBER_ID are set. The
mock never touches the network and returns IDs prefixed with `mock.` so they can never be
mistaken for real WhatsApp message IDs.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.core import metrics
from app.core.config import Settings
from app.core.exceptions import ProviderError
from app.core.logging import get_logger, mask_phone
from app.services.privacy.pii import mask_pii
from app.utils.retry import backoff_delay, parse_retry_after

logger = get_logger(__name__)

# Meta error codes that are worth retrying (throttling / temporary outages).
TRANSIENT_META_CODES = {1, 2, 4, 17, 32, 613, 80007, 130429, 131000, 131016, 131056, 133004}
# Some well-known permanent errors (documented for operators; anything not transient is permanent).
PERMANENT_META_HINTS = {
    100: "invalid_parameter",
    190: "access_token_invalid",
    131026: "message_undeliverable",
    131047: "reengagement_required_outside_24h_window",
    131051: "unsupported_message_type",
    132000: "template_param_count_mismatch",
    132001: "template_does_not_exist",
    132015: "template_paused",
    132016: "template_disabled",
}


@dataclass(slots=True)
class MetaError:
    http_status: int
    code: int | None
    subcode: int | None
    message: str
    error_type: str | None
    fbtrace_id: str | None
    details: str | None

    @property
    def retryable(self) -> bool:
        return self.http_status == 429 or self.http_status >= 500 or (
            self.code is not None and self.code in TRANSIENT_META_CODES
        )

    @property
    def label(self) -> str:
        if self.code in PERMANENT_META_HINTS:
            return PERMANENT_META_HINTS[self.code]  # type: ignore[index]
        return f"meta_error_{self.code}" if self.code is not None else f"http_{self.http_status}"


def parse_meta_error(response: httpx.Response) -> MetaError:
    try:
        err = response.json().get("error", {})
    except ValueError:
        err = {}
    if not isinstance(err, dict):
        err = {}
    data = err.get("error_data") if isinstance(err.get("error_data"), dict) else {}
    return MetaError(
        http_status=response.status_code,
        code=err.get("code") if isinstance(err.get("code"), int) else None,
        subcode=err.get("error_subcode") if isinstance(err.get("error_subcode"), int) else None,
        message=str(err.get("message") or response.reason_phrase)[:500],
        error_type=err.get("type"),
        fbtrace_id=err.get("fbtrace_id"),
        details=str(data.get("details"))[:500] if data and data.get("details") else None,
    )


@dataclass(slots=True)
class SendResult:
    message_id: str
    raw: dict[str, Any] = field(default_factory=dict)
    mock: bool = False


class WhatsAppClient(Protocol):
    is_mock: bool

    async def send(self, to: str, payload: dict[str, Any]) -> SendResult: ...
    async def send_text_message(self, to: str, text: str, preview_url: bool = False) -> SendResult: ...
    async def send_template_message(
        self, to: str, template_name: str, language: str, components: list[dict[str, Any]] | None = None
    ) -> SendResult: ...
    async def send_media_message(
        self, to: str, media_type: str, *, media_id: str | None = None, link: str | None = None,
        caption: str | None = None, filename: str | None = None,
    ) -> SendResult: ...
    async def send_location_message(
        self, to: str, latitude: float, longitude: float, name: str | None = None, address: str | None = None
    ) -> SendResult: ...
    async def mark_message_as_read(self, message_id: str) -> bool: ...
    async def get_template(self, template_name: str, language: str | None = None) -> dict[str, Any] | None: ...
    async def health_check(self) -> dict[str, Any]: ...


class _PayloadBuilders:
    """Builds Graph API message payloads; shared by real and mock clients."""

    async def send(self, to: str, payload: dict[str, Any]) -> SendResult:  # pragma: no cover
        raise NotImplementedError

    async def send_text_message(self, to: str, text: str, preview_url: bool = False) -> SendResult:
        return await self.send(to, {"type": "text", "text": {"body": text[:4096], "preview_url": preview_url}})

    async def send_template_message(
        self, to: str, template_name: str, language: str, components: list[dict[str, Any]] | None = None
    ) -> SendResult:
        template: dict[str, Any] = {"name": template_name, "language": {"code": language}}
        if components:
            template["components"] = components
        return await self.send(to, {"type": "template", "template": template})

    async def send_media_message(
        self, to: str, media_type: str, *, media_id: str | None = None, link: str | None = None,
        caption: str | None = None, filename: str | None = None,
    ) -> SendResult:
        if media_type not in ("image", "document", "video", "audio"):
            raise ValueError(f"Unsupported media type {media_type}")
        if not (media_id or link):
            raise ValueError("media_id or link is required")
        media: dict[str, Any] = {"id": media_id} if media_id else {"link": link}
        if caption and media_type in ("image", "document", "video"):
            media["caption"] = caption[:1024]
        if filename and media_type == "document":
            media["filename"] = filename[:255]
        return await self.send(to, {"type": media_type, media_type: media})

    async def send_location_message(
        self, to: str, latitude: float, longitude: float, name: str | None = None, address: str | None = None
    ) -> SendResult:
        location: dict[str, Any] = {"latitude": latitude, "longitude": longitude}
        if name:
            location["name"] = name[:255]
        if address:
            location["address"] = address[:500]
        return await self.send(to, {"type": "location", "location": location})


class MetaWhatsAppClient(_PayloadBuilders):
    is_mock = False

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        if not settings.meta_send_configured:
            raise RuntimeError("META_ACCESS_TOKEN and META_PHONE_NUMBER_ID are required")
        self.settings = settings
        self._client = http_client
        version = settings.meta_api_version or "v22.0"
        self.base = f"{settings.meta_graph_base_url.rstrip('/')}/{version}"

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.settings.meta_timeout_seconds)
        return self._client

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.settings.meta_access_token}"}

    async def _request(self, method: str, url: str, *, json: dict[str, Any] | None = None,
                       params: dict[str, Any] | None = None, retries: int | None = None) -> dict[str, Any]:
        max_retries = self.settings.meta_max_retries if retries is None else retries
        for attempt in range(max_retries + 1):
            start = time.perf_counter()
            try:
                response = await self._http().request(method, url, json=json, params=params, headers=self._headers)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                metrics.inc("meta_requests", {"outcome": "network_error"})
                if attempt >= max_retries:
                    raise ProviderError("meta", f"network error: {type(exc).__name__}", retryable=True) from exc
                await asyncio.sleep(backoff_delay(attempt))
                continue
            finally:
                metrics.observe_ms("meta_latency", (time.perf_counter() - start) * 1000)
            if response.is_success:
                metrics.inc("meta_requests", {"outcome": "ok"})
                try:
                    data = response.json()
                except ValueError as exc:
                    raise ProviderError("meta", "invalid JSON response", retryable=False) from exc
                return data if isinstance(data, dict) else {"data": data}
            err = parse_meta_error(response)
            metrics.inc("meta_requests", {"outcome": err.label})
            logger.warning(
                "meta_api_error",
                extra={"http_status": err.http_status, "meta_code": err.code, "meta_subcode": err.subcode,
                       "retryable": err.retryable, "fbtrace_id": err.fbtrace_id, "attempt": attempt,
                       # Meta's own explanation (e.g. "Object with ID ... does not exist"); masked for safety.
                       "meta_message": mask_pii(err.message).text[:300],
                       "meta_details": mask_pii(err.details).text[:300] if err.details else None},
            )
            if not err.retryable or attempt >= max_retries:
                raise ProviderError("meta", err.message, retryable=err.retryable, code=err.label,
                                    status_code=err.http_status)
            await asyncio.sleep(backoff_delay(attempt, retry_after=parse_retry_after(response.headers.get("retry-after"))))
        raise ProviderError("meta", "retries exhausted", retryable=True)  # pragma: no cover

    async def send(self, to: str, payload: dict[str, Any]) -> SendResult:
        body = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, **payload}
        data = await self._request("POST", f"{self.base}/{self.settings.meta_phone_number_id}/messages", json=body)
        messages = data.get("messages") or []
        if not messages or not isinstance(messages[0], dict) or not messages[0].get("id"):
            raise ProviderError("meta", "send response missing message id", retryable=False)
        logger.info("whatsapp_message_sent", extra={"to": mask_phone(to), "type": payload.get("type")})
        return SendResult(message_id=str(messages[0]["id"]), raw=data)

    async def mark_message_as_read(self, message_id: str) -> bool:
        try:
            await self._request(
                "POST", f"{self.base}/{self.settings.meta_phone_number_id}/messages",
                json={"messaging_product": "whatsapp", "status": "read", "message_id": message_id}, retries=0,
            )
            return True
        except ProviderError:
            return False

    async def get_template(self, template_name: str, language: str | None = None) -> dict[str, Any] | None:
        if not self.settings.meta_waba_id:
            raise ProviderError("meta", "META_WABA_ID is required to validate templates")
        data = await self._request(
            "GET", f"{self.base}/{self.settings.meta_waba_id}/message_templates",
            params={"name": template_name, "fields": "name,status,language,category,components", "limit": 50},
        )
        for tpl in data.get("data") or []:
            if tpl.get("name") == template_name and (language is None or tpl.get("language") == language):
                return dict(tpl)
        return None

    async def health_check(self) -> dict[str, Any]:
        try:
            data = await self._request(
                "GET", f"{self.base}/{self.settings.meta_phone_number_id}",
                params={"fields": "display_phone_number,verified_name,quality_rating"}, retries=0,
            )
            return {"ok": True, "mock": False, "verified_name": data.get("verified_name"),
                    "quality_rating": data.get("quality_rating")}
        except ProviderError as exc:
            return {"ok": False, "mock": False, "error": exc.code or "unavailable"}

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()


class MockWhatsAppClient(_PayloadBuilders):
    """Records outbound messages in memory. Used in development/test without credentials."""

    is_mock = True

    def __init__(self, approved_templates: set[str] | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.read_receipts: list[str] = []
        self.approved_templates = approved_templates or {"h2h_followup"}
        self.fail_next: ProviderError | None = None

    async def send(self, to: str, payload: dict[str, Any]) -> SendResult:
        if self.fail_next is not None:
            err, self.fail_next = self.fail_next, None
            raise err
        message_id = f"mock.wamid.{uuid.uuid4().hex}"
        self.sent.append({"to": to, "id": message_id, **payload})
        logger.info("whatsapp_mock_send", extra={"to": mask_phone(to), "type": payload.get("type")})
        return SendResult(message_id=message_id, raw={"mock": True}, mock=True)

    async def mark_message_as_read(self, message_id: str) -> bool:
        self.read_receipts.append(message_id)
        return True

    async def get_template(self, template_name: str, language: str | None = None) -> dict[str, Any] | None:
        if template_name in self.approved_templates:
            return {"name": template_name, "status": "APPROVED", "language": language or "en",
                    "category": "MARKETING"}
        return None

    async def health_check(self) -> dict[str, Any]:
        return {"ok": True, "mock": True, "note": "Mock WhatsApp client: no messages leave this process"}


def build_whatsapp_client(settings: Settings) -> WhatsAppClient:
    if settings.use_whatsapp_mock:
        return MockWhatsAppClient()
    return MetaWhatsAppClient(settings)
