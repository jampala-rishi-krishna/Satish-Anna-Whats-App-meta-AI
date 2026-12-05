# H2H WhatsApp AI Backend

Production-oriented FastAPI backend for **Hair 2 Hair Studio (H2H)**: an AI WhatsApp customer-support and
lead-generation agent on the Meta WhatsApp Cloud API.

**Meta webhook callback URL (GET verification + POST events, same path):**

```
https://YOUR_PUBLIC_DOMAIN/webhooks/whatsapp
```

The public URL exists only after deployment with DNS + HTTPS (see [DEPLOYMENT.md](DEPLOYMENT.md)). The backend is
**not connected to Meta** until real credentials are configured and Meta has verified that URL.

## Features

- **Meta WhatsApp Cloud API**: webhook verification, `X-Hub-Signature-256` validation, fast acknowledgement,
  per-item deduplication, async processing, outbound text/template/image/document/location, read receipts,
  delivery-status tracking, Meta error parsing with bounded retries. Offline **mock client** when credentials are absent.
- **AI orchestration**: decisions → deterministic business rules → RAG → LLM → fact validation → idempotent send.
- **LLM**: `LLM_PROVIDER=nvidia` (default, NVIDIA NIM hosting **Mistral Large 4**, `mistralai/mistral-large-4-1t-a52b`),
  `groq` (Groq Cloud, `GROQ_MODEL` required) or `mock` (offline, dev/test only). All use the OpenAI-compatible API.
- **Jev (TypeSafe)**: one `POST /v1/systemone` call per message answers intent (`choice`), 5 lead-score
  dimensions (`score`) and 10 escalation/safety questions (`noul`). Falls back to deterministic multilingual rules.
- **Human takeover**: `AI_ACTIVE / HUMAN_ACTIVE / PAUSED / CLOSED`, row-locked transitions, audit log, re-check
  of mode immediately before every AI send, Coexistence echo → automatic takeover (configurable).
- **Knowledge base / RAG**: chunking, replaceable embeddings (local hash embedder by default), pgvector HNSW,
  hybrid scoring that prefers verified content. Every business fact carries a verification status.
- **No fabrication**: response validator blocks unverified prices, hours, phone numbers, guarantees/medical
  claims, prompt leaks and foreign links; falls back to safe multilingual messages.
- **Language policy**: replies mirror the customer's latest message — Telugu → Telugu, romanised Telugu →
  Telugu-English mix, Hindi → Hindi, Hinglish → Hinglish, English → English. Business-initiated messages and
  ambiguous first messages ("hi", "ok") use a **Telugu-English mix** by default.
- **Compliance**: opt-in/opt-out (STOP/START keywords), 24h service-window enforcement, template-only outside the
  window, campaigns **disabled by default** and admin-approved with template + consent checks.
- **Security**: JWT (access + refresh), Argon2, ADMIN/STAFF RBAC, rate limiting, body-size limit, security headers,
  secret redaction in JSON logs, audit logs.
- **Ops**: Alembic migrations, Docker Compose (API, worker, PostgreSQL+pgvector, Redis), health checks,
  Prometheus-style `/metrics`, graceful shutdown.

## Quick start (without Docker)

Requires Python 3.11+. SQLite works for local development; use PostgreSQL in production.

**Windows (PowerShell)**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env        # then edit .env (keys are optional in development)
alembic upgrade head
python scripts/seed_business.py
python scripts/seed_knowledge.py
python scripts/bootstrap_admin.py  # prompts for admin email + password (no default password)
uvicorn app.main:app --reload
# second terminal (only needed for QUEUE_BACKEND=redis or campaigns):
python -m app.workers.webhook_worker
```

**Linux / macOS**

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
alembic upgrade head
python scripts/seed_business.py && python scripts/seed_knowledge.py
python scripts/bootstrap_admin.py
uvicorn app.main:app --reload
python -m app.workers.webhook_worker   # separate terminal
```

Open http://localhost:8000/docs (OpenAPI is disabled when `APP_ENV=production`).
Check providers: `python scripts/check_providers.py`.

With the default `QUEUE_BACKEND=inline`, webhook events are processed inside the API process; the worker is
still useful as a DB sweeper for failed/stuck events.

## Quick start (Docker)

```bash
cd backend
cp .env.example .env          # set POSTGRES_PASSWORD, SECRET_KEY, JWT_SECRET_KEY, provider keys
docker compose up --build -d
docker compose exec api alembic upgrade head
docker compose exec api python scripts/seed_business.py
docker compose exec api python scripts/seed_knowledge.py
docker compose exec api python scripts/bootstrap_admin.py
curl http://localhost:8000/health/ready
```

## Tests and quality

```bash
pytest -q          # no real Groq/NVIDIA/Jev/Meta keys needed; all providers are mocked
ruff check .
mypy app
```

## Configuration highlights

See `.env.example` for every variable with comments. Key ones:

| Variable | Purpose |
|---|---|
| `APP_ENV` | `development` / `test` / `production` (production validates config and fails fast) |
| `DATABASE_URL` | `postgresql+asyncpg://...` (prod) or `sqlite+aiosqlite:///./h2h_dev.db` (dev) |
| `LLM_PROVIDER` | `nvidia` (default), `groq`, `mock` |
| `NVIDIA_API_KEY`, `NVIDIA_MODEL` | NVIDIA NIM; default model `mistralai/mistral-large-4-1t-a52b` |
| `GROQ_API_KEY`, `GROQ_MODEL` | Groq Cloud (model never hardcoded) |
| `TYPESAFE_API_KEY`, `JEV_ENABLED` | Jev decision engine |
| `META_*` | Meta App ID/secret, verify token, access token, phone number ID, WABA ID, API version |
| `QUEUE_BACKEND`, `REDIS_URL` | `inline` or `redis` |
| `CAMPAIGNS_ENABLED` | bulk campaigns; `false` by default |

## Project layout

```
backend/
  app/
    api/            router.py, deps.py, v1/ (health, webhooks, auth, conversations, customers, leads,
                    business, knowledge, campaigns, ai, admin)
    core/           config, logging, security, exceptions, middleware, constants, metrics
    database/       session, base (portable types), init_db, seed_data
    models/         SQLAlchemy models (17 tables)
    schemas/        Pydantic v2 request/response schemas
    repositories/   data access (customers, conversations, messages, leads, knowledge, webhooks)
    services/       whatsapp/, ai/, knowledge/, conversations/, business/, campaigns, audit, container
    workers/        queue (inline/redis), webhook_worker (processor + worker process), campaign_worker
    prompts/        h2h_system.md (versioned system prompt)
    utils/          phone numbers, dates, idempotency, pagination, retry, language
  alembic/          migrations (0001_initial_schema)
  scripts/          bootstrap_admin, seed_business, seed_knowledge, check_providers
  tests/            pytest suite (mocked providers)
  legacy/           the original 0.1 prototype (not imported; kept for reference)
```

## Documentation

- [API_REFERENCE.md](API_REFERENCE.md) — every endpoint with examples
- [ARCHITECTURE.md](ARCHITECTURE.md) — design, flows, decision logic, data model
- [META_SETUP.md](META_SETUP.md) — Meta app, webhook, Coexistence vs migration
- [DEPLOYMENT.md](DEPLOYMENT.md) — Oracle Cloud Ubuntu + Docker + Caddy
- [SECURITY.md](SECURITY.md) — security controls and secret handling
- [CHANGELOG.md](CHANGELOG.md)

## Business data note

Seeded H2H facts come from the official websites (hair2hair.in, hair2hairstudio.com) and third-party listings,
each tagged with a verification status. Branch hours and the Dilsukhnagar phone number are **not confirmed**;
no prices are published. The owner confirms facts via `PATCH /api/v1/branches/{id}` and
`PATCH /api/v1/services/{id}`; only verified facts are stated to customers.
