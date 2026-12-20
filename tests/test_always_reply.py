"""ALWAYS_REPLY mode (default in production): the AI answers every customer message."""

import time
import uuid
from datetime import timedelta

import pytest

from app.main import app
from app.utils.dates import utcnow
from tests.conftest import (conversation_for, db, drain, new_wa_id, post_webhook, send_customer_message,
                            sent_to)


@pytest.fixture
def always(client, monkeypatch):
    monkeypatch.setattr(app.state.container.settings, "always_reply", True)


def test_human_takeover_does_not_stop_replies(client, wa, llm, staff_headers, always, monkeypatch):
    monkeypatch.setattr(app.state.container.settings, "takeover_on_business_app_reply", False)
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "hello I need info on hair weaving")
    conv = conversation_for(client, wa_id)
    client.post(f"/api/v1/conversations/{conv.id}/takeover", json={"reason": "test"}, headers=staff_headers)
    before = len(sent_to(wa, wa_id))
    llm.next_reply = "Weaving lo patch ni mee existing hair tho braid chesi fix chestaru andi."
    send_customer_message(client, wa_id, "weaving ela chestaru?")
    replies = sent_to(wa, wa_id)
    assert len(replies) == before + 1
    assert "braid" in replies[-1]["text"]["body"]
    assert conversation_for(client, wa_id).automation_mode == "AI_ACTIVE"


def test_human_request_is_answered_not_escalated(client, wa, llm, always):
    wa_id = new_wa_id()
    llm.next_reply = "Sure andi, maa team ki cheptanu. Meeku emaina doubt unte ikkade adagandi."
    send_customer_message(client, wa_id, "I want to talk to a human")
    assert "maa team" in sent_to(wa, wa_id)[-1]["text"]["body"]
    assert conversation_for(client, wa_id).automation_mode == "AI_ACTIVE"


def test_validator_issue_keeps_ai_reply(client, wa, llm, always):
    wa_id = new_wa_id()
    llm.next_reply = "Dilsukhnagar branch 10 AM ki open avutundi andi."  # unlisted time: strict mode would block
    send_customer_message(client, wa_id, "Dilsukhnagar timings enti?")
    assert sent_to(wa, wa_id)[-1]["text"]["body"].startswith("Dilsukhnagar branch 10 AM")


def _staff_echo(client, wa_id, body="Hi sir, nenu Satish, cheppandi"):
    echo = {"object": "whatsapp_business_account", "entry": [{"id": "WABA123", "changes": [{
        "field": "smb_message_echoes", "value": {
            "messaging_product": "whatsapp", "metadata": {"phone_number_id": "PNID123"},
            "message_echoes": [{"from": "15550000000", "to": wa_id, "id": f"wamid.echo.{uuid.uuid4().hex}",
                                "timestamp": str(int(time.time())), "type": "text", "text": {"body": body}}]}}]}]}
    assert post_webhook(client, echo).status_code == 200
    drain(client)


def test_staff_reply_from_phone_pauses_ai_then_resumes(client, wa, llm, always, monkeypatch):
    """Coexistence: staff reply from the WhatsApp Business app -> AI stays quiet in that chat,
    and comes back after HUMAN_TAKEOVER_AUTO_RELEASE_MINUTES without staff activity."""
    s = app.state.container.settings
    monkeypatch.setattr(s, "takeover_on_business_app_reply", True)
    monkeypatch.setattr(s, "human_takeover_auto_release_minutes", 120)
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "hello")
    _staff_echo(client, wa_id)
    assert conversation_for(client, wa_id).automation_mode == "HUMAN_ACTIVE"

    before = len(sent_to(wa, wa_id))
    send_customer_message(client, wa_id, "ok sir, price entha?")
    assert len(sent_to(wa, wa_id)) == before  # AI stays quiet while staff handle the chat
    conv = conversation_for(client, wa_id)
    assert conv.automation_mode == "HUMAN_ACTIVE"

    async def age(session):
        from sqlalchemy import update

        from app.models import Conversation, Message
        c = await session.get(Conversation, conv.id)
        c.taken_over_at = c.mode_changed_at = utcnow() - timedelta(minutes=180)
        await session.execute(update(Message).where(Message.conversation_id == conv.id,
                                                    Message.direction == "OUTBOUND")
                              .values(created_at=utcnow() - timedelta(minutes=180)))
        await session.commit()
    db(client, age)

    llm.next_reply = "Price consultation tarvata cheptaru andi."
    send_customer_message(client, wa_id, "hello again")
    assert len(sent_to(wa, wa_id)) == before + 1  # AI is back after the quiet window
    assert conversation_for(client, wa_id).automation_mode == "AI_ACTIVE"
