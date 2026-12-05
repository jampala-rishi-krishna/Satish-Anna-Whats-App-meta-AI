import json

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import ProviderError
from app.services.whatsapp import client as wa_module
from app.services.whatsapp.client import MetaWhatsAppClient, MockWhatsAppClient, parse_meta_error


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    monkeypatch.setattr(wa_module, "backoff_delay", lambda *a, **k: 0)


def _settings(**kw):
    base = dict(meta_access_token="tok", meta_phone_number_id="PNID", meta_waba_id="WABA", meta_api_version="v22.0",
                meta_max_retries=2, whatsapp_mock_mode=False)
    base.update(kw)
    return Settings(_env_file=None, **base)


def _client(handler, **kw):
    return MetaWhatsAppClient(_settings(**kw), http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def _ok(request):
    return httpx.Response(200, json={"messaging_product": "whatsapp", "messages": [{"id": "wamid.OK"}]})


async def test_send_text_payload_and_auth():
    captured = {}

    def handler(request):
        captured["url"] = str(request.url)
        captured["auth"] = request.headers["authorization"]
        captured["body"] = json.loads(request.content)
        return _ok(request)

    result = await _client(handler).send_text_message("918121999243", "Hello")
    assert result.message_id == "wamid.OK" and not result.mock
    assert captured["url"] == "https://graph.facebook.com/v22.0/PNID/messages"
    assert captured["auth"] == "Bearer tok"
    assert captured["body"] == {"messaging_product": "whatsapp", "recipient_type": "individual",
                                "to": "918121999243", "type": "text",
                                "text": {"body": "Hello", "preview_url": False}}


async def test_permanent_error_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, json={"error": {"message": "Re-engagement message", "type": "OAuthException",
                                                   "code": 131047, "fbtrace_id": "x"}})

    with pytest.raises(ProviderError) as exc:
        await _client(handler).send_text_message("918121999243", "late")
    assert len(calls) == 1
    assert exc.value.retryable is False
    assert exc.value.code == "reengagement_required_outside_24h_window"


async def test_rate_limit_retried_then_success():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"error": {"message": "rate", "code": 130429}})
        if len(calls) == 2:
            return httpx.Response(400, json={"error": {"message": "throughput", "code": 130429}})
        return _ok(request)

    result = await _client(handler).send_text_message("918121999243", "hi")
    assert result.message_id == "wamid.OK" and len(calls) == 3


async def test_retries_are_bounded():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503, json={})

    with pytest.raises(ProviderError) as exc:
        await _client(handler, meta_max_retries=2).send_text_message("918121999243", "hi")
    assert len(calls) == 3 and exc.value.retryable


async def test_template_media_location_payloads():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return _ok(request)

    c = _client(handler)
    await c.send_template_message("91999", "h2h_followup", "en", [{"type": "body", "parameters": []}])
    await c.send_media_message("91999", "image", link="https://hair2hair.in/a.jpg", caption="cap")
    await c.send_media_message("91999", "document", media_id="M1", filename="brochure.pdf")
    await c.send_location_message("91999", 17.264, 80.1456, "H2H Khammam", "Star Complex")
    assert bodies[0]["template"] == {"name": "h2h_followup", "language": {"code": "en"},
                                     "components": [{"type": "body", "parameters": []}]}
    assert bodies[1]["image"] == {"link": "https://hair2hair.in/a.jpg", "caption": "cap"}
    assert bodies[2]["document"] == {"id": "M1", "filename": "brochure.pdf"}
    assert bodies[3]["location"]["latitude"] == 17.264 and bodies[3]["type"] == "location"


async def test_mark_read_and_template_lookup():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"name": "h2h_followup", "status": "APPROVED",
                                                       "language": "en", "category": "MARKETING"}]})
        return httpx.Response(200, json={"success": True})

    c = _client(handler)
    assert await c.mark_message_as_read("wamid.1") is True
    tpl = await c.get_template("h2h_followup", "en")
    assert tpl and tpl["status"] == "APPROVED"
    assert await c.get_template("missing") is None


async def test_media_validation():
    c = MockWhatsAppClient()
    with pytest.raises(ValueError):
        await c.send_media_message("91999", "sticker", media_id="x")
    with pytest.raises(ValueError):
        await c.send_media_message("91999", "image")


def test_parse_meta_error_handles_garbage():
    err = parse_meta_error(httpx.Response(500, text="<html>oops</html>"))
    assert err.http_status == 500 and err.code is None and err.retryable


def test_real_client_requires_credentials():
    with pytest.raises(RuntimeError):
        MetaWhatsAppClient(Settings(_env_file=None, meta_access_token=None, meta_phone_number_id=None))
