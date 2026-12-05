from tests.conftest import run


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert "x-request-id" in r.headers and r.headers["x-content-type-options"] == "nosniff"


def test_liveness(client):
    assert client.get("/health/live").json() == {"status": "alive"}


def test_readiness_checks_database(client):
    r = client.get("/health/ready")
    assert r.status_code == 200
    assert r.json()["checks"]["database"] == "ok"


def test_database_connectivity(client):
    from sqlalchemy import text

    from app.database.session import get_session_factory

    async def q():
        async with get_session_factory()() as s:
            return (await s.execute(text("SELECT 1"))).scalar()

    assert run(client, q) == 1


def test_providers_requires_admin(client, staff_headers, admin_headers):
    assert client.get("/health/providers").status_code == 401
    assert client.get("/health/providers", headers=staff_headers).status_code == 403
    r = client.get("/health/providers", headers=admin_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["llm"]["mock"] is True and body["whatsapp"]["mock"] is True
    assert body["jev"]["ok"] is False  # disabled in tests -> fallback rules


def test_metrics_endpoint(client):
    r = client.get("/metrics")
    assert r.status_code == 200 and "h2h_http_requests_total" in r.text
