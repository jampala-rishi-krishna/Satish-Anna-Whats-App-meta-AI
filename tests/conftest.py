"""Shared fixtures. Environment is configured BEFORE the app is imported so no test can ever
reach a real provider (the developer .env may contain live keys)."""

from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any, TypeVar

_TMP = Path(tempfile.mkdtemp(prefix="h2h_tests_"))
os.environ.update(
    {
        "APP_ENV": "test",
        "DEBUG": "false",
        "DATABASE_URL": f"sqlite+aiosqlite:///{(_TMP / 'test.db').as_posix()}",
        "LLM_PROVIDER": "mock",
        "EMBEDDING_PROVIDER": "hash",  # offline embeddings in tests (the real .env uses nvidia)
        "EMBEDDING_API_KEY": "",
        "NVIDIA_API_KEY": "",
        "GROQ_API_KEY": "",
        "TYPESAFE_API_KEY": "",
        "JEV_ENABLED": "false",
        "ALWAYS_REPLY": "false",  # most tests cover the strict mode; see test_always_reply.py
        "TAKEOVER_ON_BUSINESS_APP_REPLY": "true",
        "WHATSAPP_MOCK_MODE": "true",
        "META_ACCESS_TOKEN": "",
        "META_PHONE_NUMBER_ID": "",
        "META_VERIFY_TOKEN": "test-verify-token",
        "META_APP_SECRET": "test-app-secret",
        "QUEUE_BACKEND": "inline",
        "REDIS_URL": "",
        "AUTO_CREATE_TABLES": "true",
        "RATE_LIMIT_PER_MINUTE": "100000",
        "LOGIN_RATE_LIMIT_PER_MINUTE": "100000",
        "CAMPAIGNS_ENABLED": "false",
        "MARK_INBOUND_AS_READ": "true",
        "LOG_LEVEL": "WARNING",
    }
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app.core.constants import StaffRole  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.database.init_db import seed_business, seed_knowledge  # noqa: E402
from app.database.session import get_session_factory  # noqa: E402
from app.main import app  # noqa: E402
from app.models import StaffUser  # noqa: E402
from app.services.knowledge.embeddings import HashEmbedder  # noqa: E402
from app.services.whatsapp.signature import compute_signature  # noqa: E402

T = TypeVar("T")
ADMIN_EMAIL, STAFF_EMAIL = "admin@hair2hair-test.com", "staff@hair2hair-test.com"
PASSWORD = "Str0ng!Passw0rd"


@pytest.fixture(scope="session")
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        c.portal.call(_seed)
        yield c


async def _seed() -> None:
    async with get_session_factory()() as session:
        await seed_business(session)
        await seed_knowledge(session, HashEmbedder())
        for email, role in ((ADMIN_EMAIL, StaffRole.ADMIN), (STAFF_EMAIL, StaffRole.STAFF)):
            session.add(StaffUser(email=email, full_name=role.value.title(), password_hash=hash_password(PASSWORD),
                                  role=role.value))
        await session.commit()


def run(client: TestClient, fn: Callable[..., Awaitable[T]], *args: Any) -> T:
    """Run an async function on the app's event loop."""
    return client.portal.call(fn, *args)


async def _with_session(fn: Callable[[Any], Awaitable[T]]) -> T:
    async with get_session_factory()() as session:
        return await fn(session)


def db(client: TestClient, fn: Callable[[Any], Awaitable[T]]) -> T:
    """Run `fn(session)` against the test database."""
    return client.portal.call(_with_session, fn)


def drain(client: TestClient) -> None:
    client.portal.call(app.state.queue.drain)


def _login(client: TestClient, email: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="session")
def admin_headers(client: TestClient) -> dict[str, str]:
    return _login(client, ADMIN_EMAIL)


@pytest.fixture(scope="session")
def staff_headers(client: TestClient) -> dict[str, str]:
    return _login(client, STAFF_EMAIL)


@pytest.fixture
def llm(client: TestClient) -> Any:
    mock = app.state.container.llm
    mock.next_reply, mock.fail_with = None, None
    return mock


@pytest.fixture
def wa(client: TestClient) -> Any:
    mock = app.state.container.whatsapp
    mock.fail_next = None
    return mock


def new_wa_id() -> str:
    return "9198" + str(uuid.uuid4().int)[:8]


def message_payload(wa_id: str, text: str | None = "hello", msg_id: str | None = None,
                    mtype: str = "text", name: str = "Test Customer") -> dict[str, Any]:
    msg: dict[str, Any] = {"from": wa_id, "id": msg_id or f"wamid.{uuid.uuid4().hex}",
                           "timestamp": str(int(time.time())), "type": mtype}
    if mtype == "text":
        msg["text"] = {"body": text}
    elif mtype == "image":
        msg["image"] = {"id": "media123", "mime_type": "image/jpeg"}
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "WABA123", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "15550000000", "phone_number_id": "PNID123"},
            "contacts": [{"profile": {"name": name}, "wa_id": wa_id}],
            "messages": [msg],
        }}]}],
    }


def post_webhook(client: TestClient, payload: dict[str, Any] | bytes, secret: str = "test-app-secret",
                 signature: str | None = None) -> Any:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    sig = signature if signature is not None else compute_signature(raw, secret)
    return client.post("/webhooks/whatsapp", content=raw,
                       headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig})


def send_customer_message(client: TestClient, wa_id: str, text: str | None = "hello",
                          msg_id: str | None = None, mtype: str = "text") -> str:
    msg_id = msg_id or f"wamid.{uuid.uuid4().hex}"
    r = post_webhook(client, message_payload(wa_id, text, msg_id, mtype))
    assert r.status_code == 200, r.text
    drain(client)
    return msg_id


def sent_to(wa_mock: Any, wa_id: str) -> list[dict[str, Any]]:
    return [m for m in wa_mock.sent if m["to"] == wa_id]


def conversation_for(client: TestClient, wa_id: str) -> Any:
    """Latest conversation (any status) for a WhatsApp ID."""
    from sqlalchemy import select

    from app.models import Conversation, Customer

    async def q(session: Any) -> Any:
        return await session.scalar(
            select(Conversation).join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.whatsapp_id == wa_id).order_by(Conversation.created_at.desc())
        )

    return db(client, q)


def customer_for(client: TestClient, wa_id: str) -> Any:
    from sqlalchemy import select

    from app.models import Customer

    return db(client, lambda s: s.scalar(select(Customer).where(Customer.whatsapp_id == wa_id)))


def messages_for(client: TestClient, wa_id: str) -> list[Any]:
    from sqlalchemy import select

    from app.models import Customer, Message

    async def q(session: Any) -> list[Any]:
        rows = await session.execute(
            select(Message).join(Customer, Customer.id == Message.customer_id)
            .where(Customer.whatsapp_id == wa_id).order_by(Message.created_at)
        )
        return list(rows.scalars().all())

    return db(client, q)
