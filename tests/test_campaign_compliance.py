from app.core.config import get_settings
from tests.conftest import customer_for, new_wa_id, send_customer_message


def _customer(client, staff_headers, consent):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "hello")
    customer = customer_for(client, wa_id)
    if consent:
        client.post(f"/api/v1/customers/{customer.id}/{consent}", json={"source": "test"}, headers=staff_headers)
    return customer


def _campaign(template="h2h_followup", ids=()):
    return {"name": "Test campaign", "template_name": template, "category": "MARKETING",
            "customer_ids": [str(i) for i in ids]}


def test_opted_out_customer_excluded(client, wa, llm, staff_headers):
    ok = _customer(client, staff_headers, "opt-in")
    out = _customer(client, staff_headers, "opt-out")
    unknown = _customer(client, staff_headers, None)
    r = client.post("/api/v1/campaigns", json=_campaign(ids=[ok.id, out.id, unknown.id]), headers=staff_headers)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["eligible_recipients"] == 1 and body["status"] == "DRAFT"
    assert body["excluded_recipients"] == {"SKIPPED_OPT_OUT": 1, "SKIPPED_NO_CONSENT": 1}
    detail = client.get(f"/api/v1/campaigns/{body['id']}", headers=staff_headers).json()
    assert detail["recipient_counts"]["PENDING"] == 1


def test_campaign_without_eligible_recipients_blocked(client, wa, llm, staff_headers):
    out = _customer(client, staff_headers, "opt-out")
    r = client.post("/api/v1/campaigns", json=_campaign(ids=[out.id]), headers=staff_headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_eligible_recipients"


def test_invalid_template_name_rejected(client, staff_headers):
    ok = _customer(client, staff_headers, "opt-in")
    r = client.post("/api/v1/campaigns", json=_campaign(template="Bad Name!", ids=[ok.id]), headers=staff_headers)
    assert r.status_code == 422


def test_staff_cannot_approve_and_unapproved_template_blocked(client, wa, llm, staff_headers, admin_headers):
    ok = _customer(client, staff_headers, "opt-in")
    cid = client.post("/api/v1/campaigns", json=_campaign(template="not_approved_tpl", ids=[ok.id]),
                      headers=staff_headers).json()["id"]
    assert client.post(f"/api/v1/campaigns/{cid}/approve", headers=staff_headers).status_code == 403
    r = client.post(f"/api/v1/campaigns/{cid}/approve", headers=admin_headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "template_not_found"


def test_start_blocked_when_campaigns_disabled(client, wa, llm, staff_headers, admin_headers):
    assert get_settings().campaigns_enabled is False
    ok = _customer(client, staff_headers, "opt-in")
    cid = client.post("/api/v1/campaigns", json=_campaign(ids=[ok.id]), headers=staff_headers).json()["id"]
    r = client.post(f"/api/v1/campaigns/{cid}/approve", headers=admin_headers)
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    assert client.post(f"/api/v1/campaigns/{cid}/start", headers=staff_headers).status_code == 403
    r = client.post(f"/api/v1/campaigns/{cid}/start", headers=admin_headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "campaigns_disabled"


def test_campaign_sender_respects_opt_out_at_send_time(client, wa, llm, staff_headers, admin_headers, monkeypatch):
    from app.main import app
    from app.workers.campaign_worker import CampaignSender

    ok = _customer(client, staff_headers, "opt-in")
    later_out = _customer(client, staff_headers, "opt-in")
    cid = client.post("/api/v1/campaigns", json=_campaign(ids=[ok.id, later_out.id]),
                      headers=staff_headers).json()["id"]
    client.post(f"/api/v1/campaigns/{cid}/approve", headers=admin_headers)
    container = app.state.container
    monkeypatch.setattr(container.settings, "campaigns_enabled", True)
    monkeypatch.setattr(container.settings, "campaign_send_interval_seconds", 0)
    assert client.post(f"/api/v1/campaigns/{cid}/start", headers=admin_headers).json()["status"] == "RUNNING"
    client.post(f"/api/v1/customers/{later_out.id}/opt-out", headers=staff_headers)
    sender = CampaignSender(container)
    client.portal.call(sender.tick)
    client.portal.call(sender.tick)  # second tick completes the campaign
    detail = client.get(f"/api/v1/campaigns/{cid}", headers=staff_headers).json()
    assert detail["recipient_counts"] == {"SENT": 1, "SKIPPED_OPT_OUT": 1}
    assert detail["status"] == "COMPLETED"
    assert [m for m in wa.sent if m["to"] == later_out.whatsapp_id and m.get("type") == "template"] == []
