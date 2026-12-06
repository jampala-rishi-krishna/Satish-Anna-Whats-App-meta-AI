"""ALWAYS_REPLY mode (default in production): the AI answers every customer message."""

import pytest

from app.main import app
from tests.conftest import conversation_for, new_wa_id, send_customer_message, sent_to


@pytest.fixture
def always(client, monkeypatch):
    monkeypatch.setattr(app.state.container.settings, "always_reply", True)


def test_human_takeover_does_not_stop_replies(client, wa, llm, staff_headers, always):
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
