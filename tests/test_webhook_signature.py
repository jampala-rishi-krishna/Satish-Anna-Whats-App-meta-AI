import json

from app.services.whatsapp.signature import compute_signature, verify_signature
from tests.conftest import message_payload, new_wa_id, post_webhook


def test_verify_signature_unit():
    body, secret = b'{"a":1}', "s3cret"
    sig = compute_signature(body, secret)
    assert sig.startswith("sha256=")
    assert verify_signature(body, sig, secret)
    assert not verify_signature(body, sig, "other")
    assert not verify_signature(body + b" ", sig, secret)
    assert not verify_signature(body, None, secret)
    assert not verify_signature(body, "sha1=abc", secret)
    assert not verify_signature(body, sig, None)


def test_valid_signature_accepted(client):
    r = post_webhook(client, message_payload(new_wa_id(), "hi"))
    assert r.status_code == 200
    assert r.json()["accepted"] is True


def test_invalid_signature_rejected(client):
    raw = json.dumps(message_payload(new_wa_id(), "hi")).encode()
    r = post_webhook(client, raw, signature=compute_signature(raw, "wrong-secret"))
    assert r.status_code == 403


def test_missing_signature_rejected(client):
    raw = json.dumps(message_payload(new_wa_id(), "hi")).encode()
    r = client.post("/webhooks/whatsapp", content=raw, headers={"Content-Type": "application/json"})
    assert r.status_code == 403
