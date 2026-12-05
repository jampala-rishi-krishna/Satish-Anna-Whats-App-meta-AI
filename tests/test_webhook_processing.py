import time
import uuid

from tests.conftest import (
    conversation_for,
    drain,
    message_payload,
    messages_for,
    new_wa_id,
    post_webhook,
    send_customer_message,
    sent_to,
)


def test_valid_message_parsed_and_persisted(client, wa, llm):
    wa_id = new_wa_id()
    msg_id = send_customer_message(client, wa_id, "Hi, I want information about hair patches")
    msgs = messages_for(client, wa_id)
    inbound = [m for m in msgs if m.direction == "INBOUND"]
    assert len(inbound) == 1
    assert inbound[0].meta_message_id == msg_id
    assert inbound[0].text_content == "Hi, I want information about hair patches"
    assert inbound[0].sender_type == "CUSTOMER"
    conv = conversation_for(client, wa_id)
    assert conv.service_window_expires_at is not None
    assert len(sent_to(wa, wa_id)) == 1  # exactly one AI reply
    assert msg_id in wa.read_receipts


def test_duplicate_webhook_does_not_duplicate_message_or_reply(client, wa, llm):
    wa_id = new_wa_id()
    payload = message_payload(wa_id, "hair patch details please", f"wamid.{uuid.uuid4().hex}")
    first = post_webhook(client, payload)
    drain(client)
    second = post_webhook(client, payload)
    drain(client)
    assert first.json()["events"] == 1 and first.json()["duplicates"] == 0
    assert second.json()["events"] == 0 and second.json()["duplicates"] == 1
    inbound = [m for m in messages_for(client, wa_id) if m.direction == "INBOUND"]
    assert len(inbound) == 1
    assert len(sent_to(wa, wa_id)) == 1


def test_status_update_applied(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "hello there, need wig info")
    outbound = [m for m in messages_for(client, wa_id) if m.direction == "OUTBOUND"][0]
    status_payload = {"object": "whatsapp_business_account", "entry": [{"id": "WABA123", "changes": [{
        "field": "messages", "value": {"metadata": {"phone_number_id": "PNID123"}, "statuses": [
            {"id": outbound.meta_message_id, "status": "read", "timestamp": str(int(time.time())),
             "recipient_id": wa_id}]}}]}]}
    assert post_webhook(client, status_payload).status_code == 200
    drain(client)
    updated = [m for m in messages_for(client, wa_id) if m.direction == "OUTBOUND"][0]
    assert updated.delivery_status == "READ"
    assert updated.read_at is not None


def test_business_app_echo_sets_human_active(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "hello need some info about wigs")
    echo = {"object": "whatsapp_business_account", "entry": [{"id": "WABA123", "changes": [{
        "field": "smb_message_echoes", "value": {
            "messaging_product": "whatsapp", "metadata": {"phone_number_id": "PNID123"},
            "message_echoes": [{"from": "15550000000", "to": wa_id, "id": f"wamid.{uuid.uuid4().hex}",
                                "timestamp": str(int(time.time())), "type": "text",
                                "text": {"body": "Hi, this is staff"}}]}}]}]}
    assert post_webhook(client, echo).status_code == 200
    drain(client)
    conv = conversation_for(client, wa_id)
    assert conv.automation_mode == "HUMAN_ACTIVE"
    staff_msgs = [m for m in messages_for(client, wa_id) if m.sender_type == "BUSINESS_APP"]
    assert len(staff_msgs) == 1
    before = len(sent_to(wa, wa_id))
    send_customer_message(client, wa_id, "ok thanks, what about price?")
    assert len(sent_to(wa, wa_id)) == before  # AI stays silent


def test_malformed_json_returns_400(client):
    assert post_webhook(client, b"{not json").status_code == 400


def test_unknown_payload_is_acknowledged(client):
    r = post_webhook(client, {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {}}]}]})
    assert r.status_code == 200 and r.json()["events"] == 0


def test_non_text_message_gets_safe_reply_and_attention(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, None, mtype="image")
    assert len(sent_to(wa, wa_id)) == 1
    assert conversation_for(client, wa_id).needs_attention is True


def test_admin_webhook_listing_and_retry(client, admin_headers, staff_headers):
    r = client.get("/api/v1/admin/webhooks", headers=admin_headers)
    assert r.status_code == 200 and r.json()["total"] >= 1
    event = r.json()["items"][0]
    detail = client.get(f"/api/v1/admin/webhooks/{event['id']}", headers=admin_headers)
    assert detail.status_code == 200 and "payload" in detail.json()
    # processed events cannot be retried
    assert client.post(f"/api/v1/admin/webhooks/{event['id']}/retry", headers=admin_headers).status_code == 409
    assert client.get("/api/v1/admin/webhooks", headers=staff_headers).status_code == 403
