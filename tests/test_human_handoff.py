from datetime import timedelta

from app.models import Conversation
from app.models.base import utcnow
from tests.conftest import conversation_for, db, new_wa_id, send_customer_message, sent_to


def _conv(client, wa_id):
    send_customer_message(client, wa_id, "hello I need info on hair weaving")
    return conversation_for(client, wa_id)


def test_takeover_prevents_ai_response(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _conv(client, wa_id)
    r = client.post(f"/api/v1/conversations/{conv.id}/takeover", json={"reason": "VIP"}, headers=staff_headers)
    assert r.status_code == 200 and r.json()["automation_mode"] == "HUMAN_ACTIVE"
    before = len(sent_to(wa, wa_id))
    send_customer_message(client, wa_id, "what is the price of weaving?")
    assert len(sent_to(wa, wa_id)) == before
    assert conversation_for(client, wa_id).needs_attention is True


def test_release_resumes_ai(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _conv(client, wa_id)
    client.post(f"/api/v1/conversations/{conv.id}/takeover", headers=staff_headers)
    r = client.post(f"/api/v1/conversations/{conv.id}/release", json={"reason": "done"}, headers=staff_headers)
    assert r.json()["automation_mode"] == "AI_ACTIVE"
    before = len(sent_to(wa, wa_id))
    send_customer_message(client, wa_id, "ok tell me more about hair weaving")
    assert len(sent_to(wa, wa_id)) == before + 1


def test_pause_resume_close_and_invalid_transition(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _conv(client, wa_id)
    base = f"/api/v1/conversations/{conv.id}"
    assert client.post(f"{base}/pause", headers=staff_headers).json()["automation_mode"] == "PAUSED"
    before = len(sent_to(wa, wa_id))
    send_customer_message(client, wa_id, "hello? anyone there about weaving")
    assert len(sent_to(wa, wa_id)) == before
    assert client.post(f"{base}/resume", headers=staff_headers).json()["automation_mode"] == "AI_ACTIVE"
    closed = client.post(f"{base}/close", headers=staff_headers).json()
    assert closed["automation_mode"] == "CLOSED" and closed["status"] == "CLOSED"
    assert client.post(f"{base}/resume", headers=staff_headers).status_code == 409
    send_customer_message(client, wa_id, "hi again, need wig details")
    new_conv = conversation_for(client, wa_id)
    assert new_conv.id != conv.id and new_conv.automation_mode == "AI_ACTIVE"


def test_takeover_history(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _conv(client, wa_id)
    client.post(f"/api/v1/conversations/{conv.id}/takeover", json={"reason": "check"}, headers=staff_headers)
    client.post(f"/api/v1/conversations/{conv.id}/release", headers=staff_headers)
    r = client.get(f"/api/v1/conversations/{conv.id}/takeover-history", headers=staff_headers)
    assert sorted(i["action"] for i in r.json()["items"]) == ["RELEASE", "TAKEOVER"]


def test_conversation_listing_and_messages(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _conv(client, wa_id)
    r = client.get("/api/v1/conversations", params={"page_size": 5}, headers=staff_headers)
    assert r.status_code == 200 and r.json()["total"] >= 1 and len(r.json()["items"]) <= 5
    r = client.get(f"/api/v1/conversations/{conv.id}/messages", headers=staff_headers)
    assert r.json()["total"] == 2
    assert client.get(f"/api/v1/conversations/{conv.id}", headers=staff_headers).json()["id"] == str(conv.id)


def test_staff_send_message_within_window(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _conv(client, wa_id)
    r = client.post(f"/api/v1/conversations/{conv.id}/send-message", json={"type": "text", "text": "Hi from staff"},
                    headers=staff_headers)
    assert r.status_code == 200 and r.json()["sent"] is True and r.json()["mock"] is True
    assert sent_to(wa, wa_id)[-1]["text"]["body"] == "Hi from staff"


def test_staff_free_form_blocked_outside_window(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _conv(client, wa_id)

    async def expire(session):
        c = await session.get(Conversation, conv.id)
        c.service_window_expires_at = utcnow() - timedelta(hours=1)
        await session.commit()

    db(client, expire)
    r = client.post(f"/api/v1/conversations/{conv.id}/send-message", json={"type": "text", "text": "late"},
                    headers=staff_headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "template_required"


# ---------------------------------------------------------------------------------------
# Phase 2: takeover audit, staff notifications, timeout policy, concurrency
# ---------------------------------------------------------------------------------------
import asyncio  # noqa: E402
import json as _json  # noqa: E402
import time as _time  # noqa: E402
import uuid as _uuid  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.constants import TakeoverAction  # noqa: E402
from app.core.exceptions import ForbiddenError, ProviderError  # noqa: E402
from app.main import app  # noqa: E402
from app.models import HumanTakeoverLog, Message, StaffNotification, WebhookEvent  # noqa: E402
from app.repositories.webhooks import WebhookRepository  # noqa: E402
from app.services import notifications as notifications_module  # noqa: E402
from app.services.conversations.human_handoff import HumanHandoffService  # noqa: E402
from app.services.whatsapp.webhook_parser import parse_webhook  # noqa: E402
from tests.conftest import drain, message_payload, post_webhook, run  # noqa: E402


def _notifications(client, conversation_id, unread_only=True):
    async def q(session):
        stmt = select(StaffNotification).where(StaffNotification.conversation_id == conversation_id)
        if unread_only:
            stmt = stmt.where(StaffNotification.read_at.is_(None))
        return list((await session.execute(stmt)).scalars().all())
    return db(client, q)


def _takeover(client, staff_headers, wa_id):
    conv = _conv(client, wa_id)
    r = client.post(f"/api/v1/conversations/{conv.id}/takeover", json={"reason": "staff on it"},
                    headers=staff_headers)
    assert r.status_code == 200
    return conv


def _logs(client, conv_id, action=None):
    async def q(session):
        stmt = select(HumanTakeoverLog).where(HumanTakeoverLog.conversation_id == conv_id)
        if action:
            stmt = stmt.where(HumanTakeoverLog.action == action)
        return list((await session.execute(stmt)).scalars().all())
    return db(client, q)


def test_takeover_records_timestamps_and_staff_identity(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _takeover(client, staff_headers, wa_id)
    me = client.get("/api/v1/auth/me", headers=staff_headers).json()
    taken = client.get(f"/api/v1/conversations/{conv.id}", headers=staff_headers).json()
    assert taken["taken_over_at"] and taken["taken_over_by"] == me["id"] and taken["released_at"] is None
    released = client.post(f"/api/v1/conversations/{conv.id}/release", headers=staff_headers).json()
    assert released["released_at"] and released["automation_mode"] == "AI_ACTIVE"
    assert {str(log.staff_id) for log in _logs(client, conv.id)} == {me["id"]}


def test_staff_actions_require_identity_system_actions_have_none(client, wa, llm):
    wa_id = new_wa_id()
    conv = _conv(client, wa_id)

    async def staffless(session):
        with pytest.raises(ForbiddenError):
            await HumanHandoffService(session).apply(conv.id, TakeoverAction.TAKEOVER)
        with pytest.raises(ForbiddenError):
            await HumanHandoffService(session).apply(conv.id, TakeoverAction.RELEASE)
        # System actions ignore any staff id passed in.
        return await HumanHandoffService(session).apply(conv.id, TakeoverAction.AUTO_ESCALATION,
                                                        staff_id=_uuid.uuid4(), reason="Auto-escalation: complaint")

    escalated = db(client, staffless)
    assert escalated.automation_mode == "HUMAN_ACTIVE" and escalated.taken_over_by is None
    [log] = _logs(client, conv.id)
    assert log.staff_id is None and log.reason == "Auto-escalation: complaint"
    assert [n.type for n in _notifications(client, conv.id)] == ["AUTO_ESCALATED"]


def test_medical_suitability_escalation_notification(client, wa, llm):
    wa_id = new_wa_id()
    conv = _conv(client, wa_id)

    async def escalate(session):
        return await HumanHandoffService(session).apply(
            conv.id, TakeoverAction.AUTO_ESCALATION, reason="Auto-escalation: medical_suitability")

    db(client, escalate)
    assert [n.type for n in _notifications(client, conv.id)] == ["MEDICAL_SUITABILITY"]


def test_human_active_blocks_every_automatic_reply_except_consent(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    _takeover(client, staff_headers, wa_id)
    before = len(sent_to(wa, wa_id))
    send_customer_message(client, wa_id, "price entha?")  # would be an AI reply
    send_customer_message(client, wa_id, "I want to talk to the owner, very bad service")  # escalation ack
    send_customer_message(client, wa_id, None, mtype="image")  # non-text acknowledgement
    assert len(sent_to(wa, wa_id)) == before
    send_customer_message(client, wa_id, "STOP")  # consent confirmations are still sent
    sent = sent_to(wa, wa_id)
    assert len(sent) == before + 1 and "unsubscribe" in sent[-1]["text"]["body"].lower()
    assert conversation_for(client, wa_id).automation_mode == "HUMAN_ACTIVE"


def test_paused_blocks_automatic_replies(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _conv(client, wa_id)
    client.post(f"/api/v1/conversations/{conv.id}/pause", headers=staff_headers)
    before = len(sent_to(wa, wa_id))
    send_customer_message(client, wa_id, "I want to talk to a human")
    send_customer_message(client, wa_id, None, mtype="image")
    assert len(sent_to(wa, wa_id)) == before


def test_ten_concurrent_messages_during_takeover(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _takeover(client, staff_headers, wa_id)
    before = len(sent_to(wa, wa_id))
    ids = [f"wamid.burst.{i}.{_uuid.uuid4().hex[:6]}" for i in range(10)]
    for i, mid in enumerate(ids):  # 10 deliveries queued before any is processed
        assert post_webhook(client, message_payload(wa_id, f"hello? message {i}", mid)).status_code == 200
    drain(client)
    assert len(sent_to(wa, wa_id)) == before  # zero automatic replies
    stored = db(client, lambda s: s.execute(select(Message.meta_message_id).where(
        Message.meta_message_id.in_(ids))))
    assert sorted(stored.scalars().all()) == sorted(ids)  # every inbound stored
    notes = [n for n in _notifications(client, conv.id) if n.type == "CUSTOMER_MESSAGE_WHILE_HUMAN_ACTIVE"]
    assert len(notes) == 1  # one unread alert, not ten
    statuses = db(client, lambda s: s.execute(select(WebhookEvent.processing_status).where(
        WebhookEvent.message_id.in_(ids))))
    assert set(statuses.scalars().all()) == {"PROCESSED"}
    assert conversation_for(client, wa_id).automation_mode == "HUMAN_ACTIVE"


def test_notification_inbox_and_mark_read(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _takeover(client, staff_headers, wa_id)
    send_customer_message(client, wa_id, "are you there?")
    r = client.get("/api/v1/notifications", params={"unread": True, "conversation_id": str(conv.id)},
                   headers=staff_headers)
    assert r.status_code == 200 and r.json()["total"] == 1
    item = r.json()["items"][0]
    assert item["type"] == "CUSTOMER_MESSAGE_WHILE_HUMAN_ACTIVE"
    assert wa_id not in _json.dumps(item["payload"])  # phone number is masked
    read = client.post(f"/api/v1/notifications/{item['id']}/read", headers=staff_headers).json()
    assert read["read_at"] and read["read_by"]
    send_customer_message(client, wa_id, "hello again")  # after reading, a new alert can be raised
    assert len(_notifications(client, conv.id)) == 1
    assert client.get("/api/v1/notifications").status_code == 401
    assert client.post(f"/api/v1/notifications/{_uuid.uuid4()}/read", headers=staff_headers).status_code == 404


def test_human_request_escalation_creates_human_requested_notification(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "I want to talk to a real person please")
    conv = conversation_for(client, wa_id)
    assert conv.automation_mode == "HUMAN_ACTIVE" and conv.taken_over_by is None and conv.taken_over_at
    assert [n.type for n in _notifications(client, conv.id)] == ["HUMAN_REQUESTED"]


def test_business_app_echo_takeover_notifies_and_never_releases(client, wa, llm):
    wa_id = new_wa_id()
    _conv(client, wa_id)
    echo = {"object": "whatsapp_business_account", "entry": [{"id": "WABA123", "changes": [{
        "field": "smb_message_echoes", "value": {
            "messaging_product": "whatsapp", "metadata": {"phone_number_id": "PNID123"},
            "message_echoes": [{"from": "15550000000", "to": wa_id, "id": f"wamid.echo.{_uuid.uuid4().hex}",
                                "timestamp": str(int(_time.time())), "type": "text", "text": {"body": "Hi sir"}}]}}]}]}
    assert post_webhook(client, echo).status_code == 200
    drain(client)
    conv = conversation_for(client, wa_id)
    assert conv.automation_mode == "HUMAN_ACTIVE" and conv.taken_over_by is None
    assert "BUSINESS_APP_TAKEOVER" in [n.type for n in _notifications(client, conv.id)]
    send_customer_message(client, wa_id, "thanks, and the price?")  # a customer message never releases
    assert conversation_for(client, wa_id).automation_mode == "HUMAN_ACTIVE"


def _age_takeover(client, conv_id, minutes):
    async def age(session):
        from app.models import Conversation as Conv
        c = await session.get(Conv, conv_id)
        c.taken_over_at = c.mode_changed_at = utcnow() - timedelta(minutes=minutes)
        await session.commit()
    db(client, age)


def _age_outbound(client, conv_id, minutes):
    async def age(session):
        rows = (await session.execute(select(Message).where(Message.conversation_id == conv_id,
                                                            Message.direction == "OUTBOUND"))).scalars().all()
        for m in rows:
            m.created_at = utcnow() - timedelta(minutes=minutes)
        await session.commit()
    db(client, age)


def test_no_auto_release_by_default_even_after_hours(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    conv = _takeover(client, staff_headers, wa_id)
    _age_takeover(client, conv.id, 600)
    send_customer_message(client, wa_id, "hello?")
    assert conversation_for(client, wa_id).automation_mode == "HUMAN_ACTIVE"
    assert _logs(client, conv.id, "AUTO_RELEASE") == []


def test_timeout_policy_auto_releases_only_after_idle_period(client, wa, llm, staff_headers, admin_headers):
    r = client.post("/api/v1/ai/settings", json={"human_takeover_auto_release_minutes": 30}, headers=admin_headers)
    assert r.status_code == 200
    try:
        wa_id = new_wa_id()
        conv = _takeover(client, staff_headers, wa_id)
        _age_outbound(client, conv.id, 60)
        _age_takeover(client, conv.id, 10)  # only 10 idle minutes: stays with staff
        send_customer_message(client, wa_id, "hello?")
        assert conversation_for(client, wa_id).automation_mode == "HUMAN_ACTIVE"
        _age_takeover(client, conv.id, 45)  # 45 idle minutes > 30: the policy releases
        before = len(sent_to(wa, wa_id))
        send_customer_message(client, wa_id, "anyone? need wig info")
        released = conversation_for(client, wa_id)
        assert released.automation_mode == "AI_ACTIVE" and released.released_at
        assert len(sent_to(wa, wa_id)) == before + 1  # AI answers again after the policy release
        [log] = _logs(client, conv.id, "AUTO_RELEASE")
        assert log.staff_id is None and "30 minutes" in log.reason
    finally:
        client.post("/api/v1/ai/settings", json={"human_takeover_auto_release_minutes": 0}, headers=admin_headers)


def test_recent_staff_message_keeps_takeover_active(client, wa, llm, staff_headers, admin_headers):
    client.post("/api/v1/ai/settings", json={"human_takeover_auto_release_minutes": 30}, headers=admin_headers)
    try:
        wa_id = new_wa_id()
        conv = _takeover(client, staff_headers, wa_id)
        r = client.post(f"/api/v1/conversations/{conv.id}/send-message", json={"text": "Hi, Ravi here"},
                        headers=staff_headers)
        assert r.json()["sent"] is True
        _age_takeover(client, conv.id, 45)  # the takeover is old, but staff replied just now
        send_customer_message(client, wa_id, "ok thanks")
        assert conversation_for(client, wa_id).automation_mode == "HUMAN_ACTIVE"
    finally:
        client.post("/api/v1/ai/settings", json={"human_takeover_auto_release_minutes": 0}, headers=admin_headers)


def test_notify_webhook_is_signed(client, wa, llm, staff_headers, monkeypatch):
    posted = []

    async def fake_post(url, body, headers, timeout_seconds):
        posted.append((url, body, headers))

    settings = get_settings()
    monkeypatch.setattr(settings, "notify_webhook_url", "https://hooks.example.test/h2h")
    monkeypatch.setattr(settings, "notify_webhook_secret", "whsec")
    monkeypatch.setattr(notifications_module, "_post_webhook", fake_post)
    wa_id = new_wa_id()
    _takeover(client, staff_headers, wa_id)
    send_customer_message(client, wa_id, "hello?")
    run(client, notifications_module.drain_webhooks)
    assert posted, "webhook not called"
    url, body, headers = posted[-1]
    assert url == "https://hooks.example.test/h2h"
    assert headers["X-H2H-Signature"] == notifications_module.sign_body(body, "whsec")
    assert _json.loads(body)["type"] == "CUSTOMER_MESSAGE_WHILE_HUMAN_ACTIVE"
    assert wa_id not in body.decode()


async def _unreachable_webhook():
    await notifications_module._post_webhook("http://127.0.0.1:9/unreachable", b"{}", {}, 0.5)


def test_webhook_post_failure_is_logged_not_raised(client):
    run(client, _unreachable_webhook)  # must not raise


# --- one reply per Meta message under concurrency ---------------------------------------------
def test_five_concurrent_processings_of_one_event_send_one_reply(client, wa, llm):
    wa_id = new_wa_id()
    payload = message_payload(wa_id, "hair patch details please", f"wamid.conc.{_uuid.uuid4().hex}")
    [event] = parse_webhook(payload)

    async def insert(session):
        event_id = await WebhookRepository(session).insert_if_new(event.to_row())
        await session.commit()
        return event_id

    event_id = db(client, insert)
    processor = app.state.processor

    async def hammer():
        await asyncio.gather(*[processor.process(event_id) for _ in range(5)])

    run(client, hammer)
    assert len(sent_to(wa, wa_id)) == 1
    status = db(client, lambda s: s.scalar(select(WebhookEvent.processing_status).where(WebhookEvent.id == event_id)))
    assert status == "PROCESSED"


def test_duplicate_deliveries_in_a_burst_send_one_reply(client, wa, llm):
    wa_id = new_wa_id()
    payload = message_payload(wa_id, "wig price?", f"wamid.dup.{_uuid.uuid4().hex}")
    for _ in range(5):
        post_webhook(client, payload)
    drain(client)
    assert len(sent_to(wa, wa_id)) == 1


def test_llm_failure_fallback_still_marks_event_processed(client, wa, llm):
    llm.fail_with = ProviderError("nvidia", "rate_limited", retryable=True, code="rate_limited", attempts=3)
    wa_id = new_wa_id()
    mid = send_customer_message(client, wa_id, "tell me about hair bonding")
    assert len(sent_to(wa, wa_id)) == 1  # the safe fallback reply was sent
    status = db(client, lambda s: s.scalar(select(WebhookEvent.processing_status).where(WebhookEvent.message_id == mid)))
    assert status == "PROCESSED"
