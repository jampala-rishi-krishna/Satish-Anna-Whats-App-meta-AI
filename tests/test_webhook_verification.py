def test_verification_success_returns_challenge(client):
    r = client.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "test-verify-token",
                                                  "hub.challenge": "1158201444"})
    assert r.status_code == 200
    assert r.text == "1158201444"


def test_verification_wrong_token_forbidden(client):
    r = client.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "wrong",
                                                  "hub.challenge": "abc"})
    assert r.status_code == 403
    assert "abc" not in r.text


def test_verification_missing_params_forbidden(client):
    assert client.get("/webhooks/whatsapp").status_code == 403


def test_verification_wrong_mode_forbidden(client):
    r = client.get("/webhooks/whatsapp", params={"hub.mode": "unsubscribe", "hub.verify_token": "test-verify-token",
                                                  "hub.challenge": "abc"})
    assert r.status_code == 403
