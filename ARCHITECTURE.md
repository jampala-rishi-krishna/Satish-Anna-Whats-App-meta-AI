# Architecture

## Components

```
                         Meta WhatsApp Cloud API
                            │  ▲
          POST/GET webhook  │  │ Graph API (send, read receipts, templates)
                            ▼  │
┌──────────── Caddy (HTTPS, reverse proxy) ─────────────┐
│                                                       │
│  FastAPI app (app.main)                               │
│   middleware: request-id → body limit → rate limit → CORS
│   /webhooks/whatsapp  ── verify sig → parse → persist (dedup) → enqueue → 200
│   /api/v1/*           ── JWT + RBAC staff/admin APIs │
│   /health/*  /metrics                                 │
└───────┬───────────────────────────────┬───────────────┘
        │ inline queue (dev)            │ Redis list (prod)
        ▼                               ▼
  WebhookProcessor ◀──────────── Worker (app.workers.webhook_worker)
        │                         • BRPOP Redis  • DB sweep (recovery/retries)
        │                         • CampaignSender (if CAMPAIGNS_ENABLED)
        ▼
  AIOrchestrator ──► DecisionEngine ──► Jev (TypeSafe /v1/systemone) | fallback rules
        │        ──► RetrievalService ──► pgvector / knowledge_chunks
        │        ──► LLM (NVIDIA NIM Mistral Large 4 | Groq | mock)
        │        ──► ResponseValidator (verified facts only)
        │        ──► MessagingService ──► WhatsApp client (Meta | mock)
        ▼
  PostgreSQL + pgvector (source of truth)      Redis (queue, rate limits; optional)
```

Code layout: `api/` (HTTP), `services/` (business logic), `repositories/` (data access), `models/` (SQLAlchemy),
`schemas/` (Pydantic), `workers/` (background), `core/` (config, logging, security, middleware). Providers are
built once per process in `services/container.py` and injected; every provider has a mock.

## Webhook pipeline (ack fast, process async)

1. `POST /webhooks/whatsapp` reads the **raw body** and verifies `X-Hub-Signature-256` (HMAC-SHA256 with
   `META_APP_SECRET`, constant-time compare).
2. `webhook_parser.parse_webhook` splits the delivery into items, each with a dedup key:
   `msg:<wamid>`, `status:<wamid>:<status>`, `echo:<wamid>`, `error:<hash>`, `<field>:<sha256(value)>`.
3. Each item is inserted into `webhook_events` with `INSERT … ON CONFLICT DO NOTHING` on `deduplication_key`.
   Duplicates are acknowledged without reprocessing. The insert is committed **before** enqueueing.
4. New event IDs are enqueued (inline asyncio task, or `LPUSH h2h:webhook_events` in Redis). Meta gets `200` immediately.
5. `WebhookProcessor.process` **claims** the event atomically (`UPDATE … WHERE status IN (RECEIVED, FAILED<max)`),
   so only one worker wins. It then dispatches: MESSAGE → orchestrator, STATUS → delivery status (never downgraded),
   MESSAGE_ECHO → Coexistence handling, others → IGNORED (kept for audit).
6. On an exception the event becomes `FAILED` with `retry_count+1`. After `WEBHOOK_MAX_RETRIES` it becomes `DEAD`
   (dead-letter), which admins can inspect and retry via `/api/v1/admin/webhooks`.
7. The worker sweeps the DB every `WORKER_POLL_INTERVAL_SECONDS` for `RECEIVED` events older than
   `WORKER_STALE_EVENT_SECONDS`, `FAILED` events with retry budget left, and `PROCESSING` events stuck for more than 10 minutes.

**If Redis is unavailable:** health and webhook verification are unaffected. Enqueue failures are logged, and the
event is already in the DB, so the worker sweep processes it (latency up to the poll interval). The rate limiter
falls back to in-memory per-process counters. If the API starts with `QUEUE_BACKEND=redis` and Redis is down, it
falls back to the inline queue.

## Orchestrator flow (`services/ai/orchestrator.py`)

1. Persist the inbound message (`messages.meta_message_id` is unique). Upsert the customer (unique `whatsapp_id`).
   Get or create the single OPEN conversation (a partial unique index allows one OPEN conversation per customer).
   Set `last_customer_message_at` and `service_window_expires_at = +24h`, and detect the language.
2. If the message is a duplicate and a reply key already exists, stop (`skipped_duplicate`).
3. Mark the message as read (best effort).
4. `STOP`/`START` keywords: deterministic consent change plus a confirmation message (no AI).
5. Auto-release HUMAN_ACTIVE conversations after N idle minutes (0 = never, the default).
6. **Automation mode check**: anything other than `AI_ACTIVE` means no AI reply, and the conversation is flagged `needs_attention`.
7. Decisions (one Jev call, or the fallback): intent, lead score, escalation, safety. Logged to `ai_interaction_logs`.
8. Deterministic rules: update the conversation intent and lead score, capture or update the lead (budget is never inferred),
   `suppress_reply` (spam or abuse) means no reply, and `escalate` sends a handoff message and moves the conversation to HUMAN_ACTIVE.
9. RAG retrieval, branch facts and price facts are combined into the versioned system prompt plus recent history (phone numbers masked).
10. The LLM generates a reply. On a provider error, the safe fallback message for the intent is used.
11. The **response validator** runs. If it blocks the reply, the safe fallback message is used instead.
12. `MessagingService.deliver` reserves the idempotency key `reply:<inbound wamid>` and **re-checks
    automation_mode under `SELECT … FOR UPDATE`** right before sending, then sends and stores the WhatsApp message ID and status.

## Idempotency and duplicate-send prevention

- Inbound: `webhook_events.deduplication_key` and `messages.meta_message_id` are both unique.
- Outbound: `messages.idempotency_key` is unique. The send slot is reserved (status PENDING) and **committed before
  the network call**. A retry or crash after Meta accepted the message finds the key and does not resend
  (at-most-once). Keys: `reply:<wamid>`, `staff:<conversation>:<client key>`, `campaign:<campaign>:<customer>`,
  `reprocess:<wamid>:<nonce>` (allowed only if no reply was already sent).
- Campaign recipients: `(campaign_id, customer_id)` is unique.

## Human takeover state machine

| Action | From | To |
|---|---|---|
| TAKEOVER (staff) | AI_ACTIVE, PAUSED | HUMAN_ACTIVE |
| AUTO_ESCALATION (rules) | AI_ACTIVE | HUMAN_ACTIVE |
| BUSINESS_APP_REPLY (Coexistence echo) | AI_ACTIVE | HUMAN_ACTIVE |
| RELEASE (staff) | HUMAN_ACTIVE, PAUSED | AI_ACTIVE |
| AUTO_RELEASE (idle timer) | HUMAN_ACTIVE | AI_ACTIVE |
| PAUSE | AI_ACTIVE, HUMAN_ACTIVE | PAUSED |
| RESUME | PAUSED | AI_ACTIVE |
| CLOSE | any non-CLOSED | CLOSED (status CLOSED) |

Transitions lock the row, write `human_takeover_logs` and an audit entry, and return 409 when invalid.
**Reopening rule:** after CLOSE, the customer's next message opens a *new* conversation in AI_ACTIVE
(`REOPEN_CLOSED_CONVERSATIONS=true`), or in PAUSED with `needs_attention` when that setting is false.
Receiving a webhook never implies a takeover by itself. The only automatic triggers are the explicit rules above.

## Coexistence (WhatsApp Business app + Cloud API on the same number)

- Messages staff send from the WhatsApp Business app arrive as `smb_message_echoes` → `value.message_echoes[]`.
  They are stored as `sender_type=BUSINESS_APP`. When `TAKEOVER_ON_BUSINESS_APP_REPLY=true` (the default), the
  conversation switches to HUMAN_ACTIVE so the AI stops talking over staff.
- `history`, `smb_app_state_sync` and `account_update` are stored for audit only.
- Limitations: groups are not synced, calls are not represented, unsupported companion devices do not emit echoes,
  and business-app messages do not open Cloud API service windows. See [META_SETUP.md](META_SETUP.md).

## Jev decision engine (single request, many questions)

`POST {JEV_BASE_URL}/v1/systemone`, `Authorization: Bearer <TYPESAFE_API_KEY>`:

```json
{
  "model": "jev-latest",
  "state": "Latest customer message: hair patch price entha?\nEarlier customer messages: ...",
  "questions": {
    "intent": {"type": "choice", "instructions": "Classify ...", "criteria": {"GREETING": "…", "PRICE_ENQUIRY": "…"}},
    "lead_purchase_intent": {"type": "score", "instructions": "…", "criteria": ["No buying interest", "Curious", "Clear interest", "Ready to buy"]},
    "esc_human_request": {"type": "noul", "instructions": "The customer explicitly asks to talk to a human…"},
    "safety_spam": {"type": "noul", "instructions": "The message is spam…"}
  }
}
```

Response: `{"model": "...", "answers": {"intent": {"type":"choice","choice":"PRICE_ENQUIRY","confidence":0.48,
"probabilities":{...}}, "lead_urgency": {"type":"score","score":2.99,"confidence":…,"legend":{...},
"probabilities":{...}}, "esc_complaint": {"type":"noul","noul":0.05}}, "usage": {"input_tokens":…, "output_tokens":…}}`.

16 questions per message: 1 intent `choice` (20 intents), 5 lead `score`, 4 escalation `noul`, 6 safety `noul`.
Answers are validated with Pydantic (type match, known choice, every answer present). **Any** failure (disabled,
timeout, 429, 5xx, malformed answer) falls back to deterministic multilingual regex rules, so the pipeline never
crashes. The message state is PII-masked (long digit runs and emails are redacted).
Intent reconciliation: if Jev's confidence is below `INTENT_CONFIDENCE_THRESHOLD` (0.40) and the regex finds a
concrete intent, the regex intent wins.

### Lead scoring scale (0–100)

| Dimension | Weight | Levels 0..3 |
|---|---|---|
| purchase_intent | 30 | none / browsing / clear interest / ready to buy |
| service_relevance | 25 | unrelated / loosely / category / specific service |
| consultation_readiness | 20 | not ready / later / open / asks to book |
| urgency | 15 | none / future / weeks / days or event |
| engagement | 10 | minimal / short / detailed / detailed with context |

`points = weight × level / 3`, summed and rounded. Bands: **COLD 0–29, WARM 30–59, HOT 60–100**.
`purchase_intent` label: LOW for a level below 1, MEDIUM below 2, HIGH otherwise. A lead is created for lead intents
with a score of at least 20. Later messages keep the highest score seen.

### Escalation and safety rules (they can only reduce automation)

- Escalate when the intent is HUMAN_REQUEST or COMPLAINT, when `esc_human_request` or `esc_complaint` ≥ 0.6, or when the intent is REFUND_OR_PAYMENT.
- Suppress the reply for spam or abuse ≥ 0.7, or when `esc_do_not_respond` ≥ 0.8.
- Flag `needs_attention` for any escalation, `esc_staff_attention` ≥ 0.6, sensitive info, or medical topics.
- Medical topics, guarantee requests and prompt injection add guidance to the prompt (no diagnosis, no guarantees, ignore the injection).
- Model confidence alone can never send campaigns, change records beyond lead/intent tracking, make financial
  promises or take irreversible actions.

## Knowledge base and RAG

- `knowledge_documents` (title, content, category, source, verification_status), split into chunks of about 900 characters
  (paragraph/sentence aware, 150-character overlap, headings start new chunks), stored in `knowledge_chunks` with a `vector(384)` embedding.
- Embeddings: `EMBEDDING_PROVIDER=hash` (default) is a local deterministic feature-hashing embedder (word uni/bigrams +
  character trigrams, works for Telugu and Devanagari scripts, no cost). `openai_compatible` calls any `/embeddings` endpoint
  that returns 384 dimensions. Changing the dimension requires a new migration.
- Retrieval: PostgreSQL pre-selects candidates with pgvector cosine distance (HNSW index `vector_cosine_ops`).
  Each candidate is then scored as `(0.65·cosine + 0.35·keyword overlap) × verification weight`, with at most 2 chunks per document, and the top K are kept.
  Verification weights: VERIFIED_* 1.15, THIRD_PARTY_REPORTED 0.9, UNCONFIRMED 0.85. OUTDATED content is never returned.
- If nothing relevant is found, the prompt says "do not guess; offer to have the team help".
- Unconfirmed phone numbers and hours are deliberately kept **out** of knowledge text. They live on `branches` with a status.

## Response validator (`services/ai/response_validator.py`)

Blocking checks (the reply is replaced by a safe message in the reply language):
- Any money amount (₹, Rs, INR, rupees, `/-`, k/thousand/lakh) not in the verified price set. There are no verified prices today.
- Any clock time when no confirmed hours contain that hour.
- Any phone number not among confirmed branch numbers.
- Guarantee or medical-outcome claims (guarantee, 100%, regrowth, cure, permanent results…) unless negated.
- Prompt leakage (internal section names, status labels, "system prompt").
- Links to domains other than hair2hair.in or hair2hairstudio.com.

Non-blocking: more than 2 emojis are trimmed, and replies over 1,200 characters are trimmed at a sentence boundary.

## Verification statuses

`VERIFIED_OFFICIAL` (official websites), `VERIFIED_BY_OWNER` (the owner confirmed it via the API or the brief),
`THIRD_PARTY_REPORTED` (Justdial, directory listings, README), `UNCONFIRMED`, `OUTDATED`.
The AI may state a fact as confirmed only when it is VERIFIED_*. The owner verifies facts with
`PATCH /api/v1/branches/{id}` (address, phone, hours statuses) and `PATCH /api/v1/services/{id}` (prices require
`pricing_verified=true`). Re-seeding never overwrites rows that already exist.

## Language policy

`utils/language.detect_language` picks the reply language. It mirrors the customer's latest message:
Telugu script → `te`, romanised Telugu → `te-Latn` (reply in Telugu-English mix), Devanagari → `hi`,
romanised Hindi → `hi-Latn` (Hinglish), otherwise `en`. Ambiguous short messages keep the previous language, or use
the default **`te-en` (Telugu-English mix)**, which is also used for business-initiated messages. Safe fallback
messages exist in en, hi, hi-Latn, te and te-en.

## Prompt versioning

`app/prompts/h2h_system.md` starts with `<!-- prompt_version: h2h-support-v4 -->`. The version is recorded in every
`ai_interaction_logs.prompt_version`. Bump it whenever the rules change. v4 adds the company profile, the not-confirmed
list and language mirroring.

## Data model

| Table | Purpose / key constraints |
|---|---|
| businesses | H2H identity, websites, contact email |
| branches | Locations with per-fact verification status. Unique (business_id, branch_name) |
| product_services | Catalogue. Unknown facts are NULL. `pricing_verified` flag |
| customers | Unique `whatsapp_id`. Consent status, source and timestamps |
| conversations | Automation mode, 24h window, intent, lead score. **Partial unique**: one OPEN per customer |
| messages | Unique `meta_message_id` and unique `idempotency_key`. Delivery timestamps |
| leads | Unique `conversation_id`. Budget only when stated |
| knowledge_documents / knowledge_chunks | RAG. `vector(384)` with an HNSW index on PostgreSQL |
| human_takeover_logs | Every mode change |
| ai_interaction_logs | Provider, model, operation, decision JSON, latency, tokens, prompt version (no secrets, no full prompts) |
| webhook_events | Unique `deduplication_key`. Durable job record with status, retries and error |
| campaigns / campaign_recipients | Unique (campaign_id, customer_id) |
| staff_users | Argon2 hash, role, `token_version` |
| audit_logs | Actor, action, entity, details |
| app_settings | Runtime AI settings |

Primary keys are UUIDs, timestamps are UTC (`timestamptz`), and JSON columns use JSONB on PostgreSQL.
Migrations: `alembic/versions/0001_initial_schema.py` (creates the `vector` extension and the HNSW index on PostgreSQL).
