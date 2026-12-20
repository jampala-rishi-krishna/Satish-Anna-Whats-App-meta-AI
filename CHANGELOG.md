# Changelog

## 2026-12-20: Coexistence go-live (+91 81219 99243)

- **Staff reply pauses the AI** (Coexistence): with `TAKEOVER_ON_BUSINESS_APP_REPLY=true`, a reply sent by staff
  from the WhatsApp Business app (`smb_message_echoes`) switches that chat to HUMAN_ACTIVE, and the AI stays quiet
  there even in `ALWAYS_REPLY` mode. The AI comes back after `HUMAN_TAKEOVER_AUTO_RELEASE_MINUTES` without staff
  activity. Other chats are unaffected.

## 2026-12-06: prompt h2h-support-v8 (human Tenglish, real branch details)

- **Startup seeding** (`AUTO_SEED`, default on): business, branches, services and knowledge are loaded on
  startup (idempotent). Fixes the bot replying "team will confirm" on a fresh database (e.g. SQLite in `/tmp`).
- **Owner business profile**: Dilsukhnagar full address (Shop No. 90, Gaddiannaram, Lalitha Nagar) and phone
  +91 81219 99243 (VERIFIED_BY_OWNER); Khammam 9 AM - 7 PM marked confirmed (official site). New knowledge:
  hair patch types guide, who H2H helps / how a visit works, service areas (Kukatpally, Kothagudem), Instagram.
- **Prompt v8**: "Satish Anna AI Assistant" persona; answer directly with addresses/phones/timings; natural
  Tenglish with examples; no repeated welcome lines or questions.
- Fallbacks no longer say "team will confirm" for known details; branch with no listed hours -> call the number.
- Line breaks kept in replies (address blocks); reply limit 450 chars; more Tenglish words detected.

## 1.0.0 — 2026-12-02

Complete rebuild of the backend into a production-oriented service.

### Added
- Layered FastAPI app (`api/`, `services/`, `repositories/`, `models/`, `schemas/`, `workers/`, `core/`) with 58 endpoints.
- Meta WhatsApp Cloud API: GET/POST `/webhooks/whatsapp` (verification, HMAC signature, per-item dedup, fast ack),
  Graph API client (text, template, image, document, location, read receipts, template validation, Meta error
  parsing, bounded retries with jitter), and an offline mock client.
- AI orchestrator: Jev decisions, deterministic rules, RAG, LLM, response validation and idempotent send, with a
  row-locked automation-mode re-check before every AI send.
- LLM providers on the OpenAI-compatible API: NVIDIA NIM (default, Mistral Large 4 `mistralai/mistral-large-4-1t-a52b`),
  Groq Cloud (configurable model) and an offline mock.
- Jev (TypeSafe `/v1/systemone`) client with typed request/response models. One call answers intent (choice), 5 lead
  dimensions (score) and 10 escalation/safety questions (noul). Deterministic multilingual fallback.
- Lead scoring on a 0–100 scale (30/25/20/15/10 weights, COLD/WARM/HOT), automatic lead capture (budget never inferred).
- Human takeover state machine (AI_ACTIVE / HUMAN_ACTIVE / PAUSED / CLOSED), takeover history, auto-escalation, and
  Coexistence echo handling (business-app replies trigger takeover), plus optional auto-release.
- Knowledge base: chunking, local hash embedder (384 dims) or OpenAI-compatible embeddings, pgvector HNSW, hybrid
  retrieval weighted by verification status, and admin ingestion/search endpoints.
- Seeded H2H business data (business, 2 branches, 16 services, 25 knowledge documents) with a source and verification
  status for every fact, drawn from the official websites and third-party research.
- Response validator that blocks unverified prices, hours and phone numbers, guarantee/medical claims, prompt leaks and
  foreign links. Safe fallback messages in English, Hindi, Hinglish, Telugu and the Telugu-English mix.
- Language policy: mirror the customer's language, with Telugu-English mix as the default for business-initiated or ambiguous messages.
- Versioned system prompt (`h2h-support-v4`) recorded on every AI log.
- Consent: STOP/START keywords, opt-in/opt-out APIs, 24-hour service-window enforcement, template-only outside the window.
- Campaigns (disabled by default): admin approval, template and consent validation, rate-limited worker, audit logs.
- Security: JWT access/refresh with token_version revocation, Argon2, ADMIN/STAFF RBAC, rate limiting, body-size limit,
  security headers, JSON logs with redaction, request and correlation IDs, audit logs, `/metrics`.
- Background processing: DB-durable `webhook_events` job records, inline or Redis queue, worker with DB sweep, bounded
  retries, DEAD-letter state, admin retry, and graceful shutdown.
- PostgreSQL schema with 17 tables via Alembic `0001_initial_schema` (pgvector extension + HNSW). SQLite is supported for development and tests.
- Docker (non-root, health checks), docker-compose (api, worker, postgres+pgvector, redis), and a Caddy example.
- Scripts: `bootstrap_admin.py`, `seed_business.py`, `seed_knowledge.py`, `check_providers.py`.
- pytest suite with mocked providers. Docs: README, API_REFERENCE, ARCHITECTURE, META_SETUP, DEPLOYMENT, SECURITY.

### Changed
- The flat prototype modules were moved to `legacy/` (not imported).

## 0.1.0 — legacy prototype
- Flat modules (`api.py`, `models.py`, `services.py`, `database.py`): health, webhook verify/receive with
  whole-body dedup, basic models (customer, conversation, message, webhook event, takeover log), an NVIDIA/Mistral
  reply stub, a partial Jev intent call and 4 tests. Kept under `legacy/` for reference.
