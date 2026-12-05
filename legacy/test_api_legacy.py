import hashlib
import hmac

from fastapi.testclient import TestClient

from app.main import app


def test_health():
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}


def test_webhook_verification():
    with TestClient(app) as client:
        response = client.get(
            "/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "test-token",
                "hub.challenge": "abc",
            },
        )
        assert response.status_code == 200 and response.text == "abc"
        assert client.get("/webhooks/whatsapp").status_code == 403


def test_webhook_accepts_and_deduplicates():
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "from": "918121999243",
                                    "id": "wamid.test1",
                                    "text": {"body": "hello"},
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    with TestClient(app) as client:
        assert client.post("/webhooks/whatsapp", json=payload).json() == {"accepted": True}
        assert client.post("/webhooks/whatsapp", json=payload).json() == {"accepted": True}


def test_signature_validator():
    from app.services import valid_signature

    body, secret = b"payload", "secret"
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert valid_signature(body, signature, secret)
    assert not valid_signature(body, signature, "wrong")
