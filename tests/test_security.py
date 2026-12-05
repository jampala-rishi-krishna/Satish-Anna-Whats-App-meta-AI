import pytest

from app.core.security import create_token, hash_password, validate_password_strength, verify_password
from app.main import app


@pytest.mark.parametrize("path,method", [
    ("/api/v1/admin/webhooks", "get"), ("/api/v1/conversations", "get"), ("/api/v1/customers", "get"),
    ("/api/v1/leads", "get"), ("/api/v1/campaigns", "get"), ("/api/v1/ai/status", "get"),
    ("/api/v1/admin/users", "get"), ("/api/v1/business", "get"),
])
def test_unauthenticated_requests_rejected(client, path, method):
    r = getattr(client, method)(path)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthorized"


def test_staff_forbidden_on_admin_routes(client, staff_headers):
    assert client.get("/api/v1/admin/users", headers=staff_headers).status_code == 403
    assert client.post("/api/v1/admin/users", json={"email": "x@hair2hair-test.com", "password": "Abcdefgh123!"},
                       headers=staff_headers).status_code == 403


def test_invalid_and_wrong_type_tokens(client):
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401
    settings = app.state.container.settings
    refresh, _ = create_token(settings, subject="00000000-0000-0000-0000-000000000000", token_type="refresh",
                              role="ADMIN", token_version=0)
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {refresh}"}).status_code == 401


def test_login_failures_do_not_leak(client):
    r1 = client.post("/api/v1/auth/login", json={"email": "admin@hair2hair-test.com", "password": "wrong"})
    r2 = client.post("/api/v1/auth/login", json={"email": "nobody@hair2hair-test.com", "password": "wrong"})
    assert r1.status_code == r2.status_code == 401
    assert r1.json()["error"] == r2.json()["error"]


def test_refresh_and_logout_all(client, admin_headers):
    # dedicated user: logout-all revokes tokens, so do not use the shared staff fixture
    client.post("/api/v1/admin/users", json={"email": "logout.user@hair2hair-test.com",
                                             "password": "Str0ng!Passw0rd"}, headers=admin_headers)
    login = client.post("/api/v1/auth/login", json={"email": "logout.user@hair2hair-test.com",
                                                    "password": "Str0ng!Passw0rd"}).json()
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]})
    assert r.status_code == 200
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.post("/api/v1/auth/logout-all", headers=headers).status_code == 204
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401  # revoked
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]}).status_code == 401


def test_admin_user_management(client, admin_headers):
    weak = client.post("/api/v1/admin/users", json={"email": "weak@hair2hair-test.com", "password": "short"},
                       headers=admin_headers)
    assert weak.status_code == 422
    r = client.post("/api/v1/admin/users", json={"email": "new.staff@hair2hair-test.com",
                                                 "password": "An0ther!Strong", "role": "STAFF"},
                    headers=admin_headers)
    assert r.status_code == 201 and "password_hash" not in r.json() and "password" not in r.json()
    dup = client.post("/api/v1/admin/users", json={"email": "new.staff@hair2hair-test.com",
                                                   "password": "An0ther!Strong"}, headers=admin_headers)
    assert dup.status_code == 409


def test_password_hashing():
    h = hash_password("Str0ng!Passw0rd")
    assert h.startswith("$argon2") and verify_password("Str0ng!Passw0rd", h)
    assert not verify_password("nope", h) and not verify_password("x", "not-a-hash")
    with pytest.raises(ValueError):
        validate_password_strength("alllowercaseletters")


def test_request_body_limit(client):
    r = client.post("/webhooks/whatsapp", content=b"x" * 2_000_000, headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_production_config_validation():
    from app.core.config import Settings

    with pytest.raises(RuntimeError) as exc:
        Settings(_env_file=None, app_env="production", meta_app_secret=None, meta_verify_token=None,
                 database_url="sqlite+aiosqlite:///x.db").validate_runtime()
    message = str(exc.value)
    for needle in ("SECRET_KEY", "JWT_SECRET_KEY", "DATABASE_URL", "META_APP_SECRET", "META_VERIFY_TOKEN"):
        assert needle in message
