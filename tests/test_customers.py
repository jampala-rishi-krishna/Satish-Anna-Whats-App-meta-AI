import uuid

from tests.conftest import customer_for, new_wa_id, send_customer_message, sent_to


def test_list_get_patch_customer(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "hello need info about hair extensions")
    customer = customer_for(client, wa_id)
    r = client.get("/api/v1/customers", params={"search": wa_id}, headers=staff_headers)
    assert r.status_code == 200 and r.json()["total"] == 1
    r = client.get(f"/api/v1/customers/{customer.id}", headers=staff_headers)
    assert r.json()["whatsapp_id"] == wa_id and r.json()["customer_name"] == "Test Customer"
    r = client.patch(f"/api/v1/customers/{customer.id}", json={"customer_name": "Ravi", "preferred_language": "te"},
                     headers=staff_headers)
    assert r.status_code == 200 and r.json()["customer_name"] == "Ravi"
    r = client.get(f"/api/v1/customers/{customer.id}/conversations", headers=staff_headers)
    assert r.json()["total"] == 1


def test_opt_out_and_opt_in_endpoints(client, wa, llm, staff_headers):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "hello need info about hair extensions")
    customer = customer_for(client, wa_id)
    r = client.post(f"/api/v1/customers/{customer.id}/opt-out", json={"source": "phone_call"}, headers=staff_headers)
    assert r.json()["consent_status"] == "OPTED_OUT" and r.json()["opt_out_timestamp"]
    r = client.post(f"/api/v1/customers/{customer.id}/opt-in", json={"source": "in_store_form"},
                    headers=staff_headers)
    assert r.json()["consent_status"] == "OPTED_IN" and r.json()["opt_out_timestamp"] is None


def test_stop_keyword_opts_out(client, wa, llm):
    wa_id = new_wa_id()
    send_customer_message(client, wa_id, "STOP")
    assert customer_for(client, wa_id).consent_status == "OPTED_OUT"
    assert "unsubscribe" in sent_to(wa, wa_id)[0]["text"]["body"].lower()
    send_customer_message(client, wa_id, "START")
    assert customer_for(client, wa_id).consent_status == "OPTED_IN"


def test_customer_not_found(client, staff_headers):
    assert client.get(f"/api/v1/customers/{uuid.uuid4()}", headers=staff_headers).status_code == 404
