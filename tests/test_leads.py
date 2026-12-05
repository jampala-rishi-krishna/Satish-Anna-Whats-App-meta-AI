import uuid

from sqlalchemy import select

from app.models import Lead
from tests.conftest import conversation_for, customer_for, db, new_wa_id, send_customer_message


def test_ai_creates_lead_on_price_enquiry_without_budget(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "What is the price of a hair patch in Khammam? I want to visit tomorrow")
    conv = conversation_for(client, wa_id)
    lead = db(client, lambda s: s.scalar(select(Lead).where(Lead.conversation_id == conv.id)))
    assert lead is not None
    assert lead.budget is None  # never inferred
    assert lead.lead_score and lead.lead_score >= 20
    assert lead.preferred_branch_id is not None
    assert conv.branch_id == lead.preferred_branch_id


def test_lead_crud_and_assign(client, wa, llm, staff_headers, admin_headers):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "hello")
    customer = customer_for(client, wa_id)
    r = client.post("/api/v1/leads", json={"customer_id": str(customer.id), "service_interest": "Wigs",
                                           "notes": "walk-in"}, headers=staff_headers)
    assert r.status_code == 201, r.text
    lead_id = r.json()["id"]
    assert r.json()["source"] == "STAFF"
    r = client.patch(f"/api/v1/leads/{lead_id}", json={"lead_status": "QUALIFIED"}, headers=staff_headers)
    assert r.json()["lead_status"] == "QUALIFIED"
    me = client.get("/api/v1/auth/me", headers=staff_headers).json()
    r = client.post(f"/api/v1/leads/{lead_id}/assign", json={"staff_id": me["id"]}, headers=admin_headers)
    assert r.json()["assigned_to"] == me["id"]
    assert client.get(f"/api/v1/leads/{lead_id}", headers=staff_headers).status_code == 200
    r = client.get("/api/v1/leads", params={"status": "QUALIFIED"}, headers=staff_headers)
    assert any(i["id"] == lead_id for i in r.json()["items"])


def test_lead_validation(client, staff_headers):
    assert client.post("/api/v1/leads", json={"customer_id": str(uuid.uuid4())},
                       headers=staff_headers).status_code == 404
    assert client.post("/api/v1/leads", json={"customer_id": str(uuid.uuid4()), "lead_score": 500},
                       headers=staff_headers).status_code == 422
