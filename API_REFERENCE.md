# API Reference — H2H WhatsApp AI Backend (v1.0.0)

Base URL: `http://localhost:8000` locally, `https://YOUR_PUBLIC_DOMAIN` in production.
Interactive docs: `/docs` and `/redoc` (disabled when `APP_ENV=production`).

## Conventions

**Authentication.** Every endpoint is one of:
- **None**: health probes and the Meta webhook (which is protected by the Meta signature instead).
- **Staff**: `Authorization: Bearer <access_token>` with role `STAFF` or `ADMIN`.
- **Admin**: `Authorization: Bearer <access_token>` with role `ADMIN`.

Get tokens from `POST /api/v1/auth/login`. Access tokens last 30 minutes and refresh tokens last 7 days (both configurable).

**Error envelope** (all errors):

```json
{ "error": { "code": "not_found", "message": "Conversation not found" }, "request_id": "9f1c..." }
```

Validation errors (422) include `error.details: [{loc, msg, type}]`. Common codes:

| HTTP | code |
|---|---|
| 400 | `bad_request`, `malformed_json` |
| 401 | `unauthorized`, `invalid_token`, `token_expired`, `invalid_credentials` |
| 403 | `forbidden`, `invalid_signature` |
| 404 | `not_found` |
| 409 | `conflict`, `invalid_transition`, `already_replied` |
| 413 | `payload_too_large` |
| 422 | `validation_error`, `policy_violation`, `template_required`, `opted_out`, `no_eligible_recipients`, `campaigns_disabled`, `template_not_approved` |
| 429 | `rate_limited` |
| 500 | `internal_error` (no internals are leaked) |

**Pagination envelope** (list endpoints accept `?page=1&page_size=25`, where `page_size` is at most 100):

```json
{ "items": [ ... ], "total": 42, "page": 1, "page_size": 25 }
```

Every response carries an `X-Request-ID` header. You can send your own `X-Request-ID` or `X-Correlation-ID`.

---

## 1. Health

### GET /health
**Auth:** none. Basic process health.
```json
{ "status": "ok", "app": "H2H WhatsApp AI Backend", "env": "development" }
```

### GET /health/live
**Auth:** none. Liveness probe. It never touches the DB or Redis. → `{"status":"alive"}`

### GET /health/ready
**Auth:** none. Readiness: runs `SELECT 1` against the DB and pings Redis if one is configured. Returns 200, or 503 when the DB is down.
```json
{ "status": "ready", "checks": { "database": "ok", "redis": "ok" } }
```
If Redis is down, `checks.redis` reads `"unavailable (degraded: DB sweep recovers jobs)"` and the endpoint still returns 200.

### GET /health/providers
**Auth:** admin. Checks provider configuration and live connectivity. Response values come from the providers and never include secrets.
```json
{
  "llm": { "configured_provider": "nvidia", "mock": false, "ok": true, "provider": "nvidia",
           "model": "mistralai/mistral-large-4-1t-a52b", "model_available": true },
  "jev": { "ok": true, "provider": "jev", "configured": true, "model": "jev-latest", "models": [] },
  "whatsapp": { "ok": true, "mock": true, "note": "Mock WhatsApp client: no messages leave this process" },
  "embeddings": { "provider": "hash-v1" },
  "queue": "inline"
}
```

### GET /metrics *(not in OpenAPI)*
Prometheus text format. If `METRICS_TOKEN` is set, send it as `Authorization: Bearer <METRICS_TOKEN>`. If it is unset, the endpoint is open in development and returns 404 in production.

---

## 2. Meta WhatsApp webhook ⭐ (Meta callback URL)

> **Callback URL for Meta Developer App → WhatsApp → Configuration:**
> `https://YOUR_PUBLIC_DOMAIN/webhooks/whatsapp` (GET and POST on the same path)

### GET /webhooks/whatsapp — verification
**Auth:** none (verify token).
Query: `hub.mode=subscribe`, `hub.verify_token=<META_VERIFY_TOKEN>`, `hub.challenge=<string>`.

- Success: `200 text/plain`, with the body equal to `hub.challenge`.
- Failure (wrong or missing token, wrong mode, or `META_VERIFY_TOKEN` unset): `403 Forbidden`.

```bash
curl "http://localhost:8000/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=MY_TOKEN&hub.challenge=12345"
# -> 12345
```

### POST /webhooks/whatsapp — events
**Auth:** `X-Hub-Signature-256: sha256=<HMAC-SHA256(raw body, META_APP_SECRET)>`.

Business rules:
- If `META_APP_SECRET` is set, the signature is **always** verified, and an invalid signature returns `403 {"error":{"code":"invalid_signature"}}`. In production the secret is mandatory. In dev or test without a secret, the request is accepted and a warning is logged.
- The body is split into items: `messages[]`, `statuses[]`, `errors[]` and Coexistence `message_echoes[]`. Other fields (`account_update`, `history`, `smb_app_state_sync`, `message_template_status_update`) are stored for audit.
- Each item is stored once, keyed by its dedup key (`msg:<wamid>`, `status:<wamid>:<status>`, `echo:<wamid>`, `<field>:<sha256>`). Duplicate deliveries are acknowledged but not reprocessed.
- The endpoint returns immediately. All AI and Meta calls happen asynchronously in the queue/worker.
- Malformed JSON returns `400 malformed_json`. A body larger than `MAX_REQUEST_BODY_BYTES` returns 413.

Response `200`:
```json
{ "accepted": true, "events": 1, "duplicates": 0 }
```

---

## 3. Auth

### POST /api/v1/auth/login
**Auth:** none. Limited to 10 attempts per minute per IP (`LOGIN_RATE_LIMIT_PER_MINUTE`).
```json
// request
{ "email": "admin@example.com", "password": "********" }
// 200
{ "access_token": "eyJ...", "refresh_token": "eyJ...", "token_type": "bearer", "expires_at": "2026-12-02T10:30:00Z" }
```
Errors: `401 invalid_credentials`, which is the same response for an unknown email, a wrong password or an inactive user.

### POST /api/v1/auth/refresh
**Auth:** none (refresh token in body). Request: `{"refresh_token": "eyJ..."}` → same response as login. Returns `401 invalid_token` if the token was revoked through `token_version`.

### POST /api/v1/auth/logout-all
**Auth:** staff. Increments the user's `token_version`, which revokes all of their tokens. Returns `204`.

### GET /api/v1/auth/me
**Auth:** staff. Returns `StaffRead`: `{id, email, full_name, role, active, last_login_at, created_at}`.

---

## 4. Conversations

`ConversationRead`: `{id, customer_id, branch_id, whatsapp_phone_number_id, status (OPEN|CLOSED), automation_mode
(AI_ACTIVE|HUMAN_ACTIVE|PAUSED|CLOSED), assigned_staff_id, last_message_at, last_customer_message_at,
service_window_expires_at, intent, lead_score, needs_attention, created_at, updated_at}`

### GET /api/v1/conversations
**Auth:** staff. Filters: `mode`, `status`, `needs_attention`. Paginated, newest activity first.
```bash
curl -H "Authorization: Bearer $T" "http://localhost:8000/api/v1/conversations?mode=HUMAN_ACTIVE&page=1"
```

### GET /api/v1/conversations/{conversation_id}
**Auth:** staff. Returns `ConversationRead`, or 404.

### GET /api/v1/conversations/{conversation_id}/messages
**Auth:** staff. Paginated `MessageRead` in chronological order:
`{id, conversation_id, customer_id, meta_message_id, direction (INBOUND|OUTBOUND), sender_type
(CUSTOMER|AI|STAFF|BUSINESS_APP|SYSTEM), message_type, text_content, media_id, delivery_status, error,
is_ai_generated, created_at, sent_at, delivered_at, read_at}`

### GET /api/v1/conversations/{conversation_id}/takeover-history
**Auth:** staff. Paginated `TakeoverLogRead` `{id, conversation_id, staff_id, action, previous_mode, new_mode, reason, created_at}`.

### Mode-change endpoints
**Auth:** staff. Optional body `{"reason": "..."}`. Each returns `ConversationRead`. Transitions are row-locked and audited. Requesting the mode the conversation is already in is a no-op. Any other invalid transition returns `409 invalid_transition`.

| Endpoint | Allowed from | Result |
|---|---|---|
| `POST /api/v1/conversations/{id}/takeover` | AI_ACTIVE, PAUSED | HUMAN_ACTIVE. AI stops immediately. Body may also contain `"assign_to_self": true` (the default). |
| `POST /api/v1/conversations/{id}/release` | HUMAN_ACTIVE, PAUSED | AI_ACTIVE |
| `POST /api/v1/conversations/{id}/pause` | AI_ACTIVE, HUMAN_ACTIVE | PAUSED (no automation) |
| `POST /api/v1/conversations/{id}/resume` | PAUSED | AI_ACTIVE |
| `POST /api/v1/conversations/{id}/close` | any non-CLOSED | CLOSED (status CLOSED). The next customer message opens a new conversation. |

```bash
curl -X POST -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
  -d '{"reason":"Customer wants owner"}' http://localhost:8000/api/v1/conversations/<id>/takeover
```

### POST /api/v1/conversations/{conversation_id}/send-message
**Auth:** staff. Sends a WhatsApp message from staff through the Cloud API.
```json
{ "type": "text", "text": "Hello! This is Ravi from H2H.", "idempotency_key": "optional-client-key" }
```
`type` is one of `text`, `template`, `image`, `document` or `location`. Each type needs its own fields:
- `text` needs `text`.
- `template` needs `template_name`. It also takes `template_language` (default `en`) and `template_components`.
- `image` and `document` need `media_id` or an `https` `media_link`, plus an optional `caption` and, for documents, `filename`.
- `location` needs `latitude` and `longitude`, plus optional `location_name` and `location_address`.

Response:
```json
{ "sent": true, "result": "sent", "mock": true,
  "message": { "message_id": "…", "meta_message_id": "mock.wamid.…", "delivery_status": "SENT",
               "sent_at": "…", "delivered_at": null, "read_at": null, "error": null } }
```
Business rules:
- Free-form types need an open 24-hour customer service window. If the window is closed, the request returns `422 template_required`.
- Templates must be APPROVED in Meta, otherwise the request returns `422 template_not_found` or `template_not_approved`.
- Sends are idempotent per `idempotency_key`: a repeat returns `result: "duplicate"` and nothing is re-sent.
- If Meta fails, the response has `sent: false`, `result` holds the Meta error label, and the conversation is flagged `needs_attention`.

---

## 5. Customers

`CustomerRead`: `{id, whatsapp_id, phone_number, customer_name, preferred_language, email, consent_status
(UNKNOWN|OPTED_IN|OPTED_OUT), consent_source, consent_timestamp, opt_out_timestamp, created_at, updated_at}`

### GET /api/v1/customers
**Auth:** staff. Filters: `search` (WhatsApp ID or name), `consent`. Paginated.

### GET /api/v1/customers/{customer_id}
**Auth:** staff.

### PATCH /api/v1/customers/{customer_id}
**Auth:** staff. Body (all fields optional):
```json
{ "customer_name": "Ravi", "preferred_language": "te-en", "email": "ravi@example.com" }
```
`preferred_language` is one of `en`, `hi`, `hi-Latn`, `te`, `te-Latn` or `te-en`. Changes are audited.

### GET /api/v1/customers/{customer_id}/conversations
**Auth:** staff. Paginated `ConversationRead`.

### POST /api/v1/customers/{customer_id}/opt-out
**Auth:** staff. Body `{"source": "staff_api", "note": "Asked by phone"}`, which is optional. Sets OPTED_OUT and `opt_out_timestamp`. Campaigns then exclude the customer.

### POST /api/v1/customers/{customer_id}/opt-in
**Auth:** staff. Use it only with documented customer consent. Sets OPTED_IN, `consent_timestamp` and `consent_source`. Audited.

Customers can also change consent themselves by sending `STOP` or `START` on WhatsApp. The system handles these deterministically and confirms in the customer's language.

---

## 6. Leads

`LeadRead`: `{id, customer_id, conversation_id, service_interest, preferred_branch_id, purchase_intent
(LOW|MEDIUM|HIGH), lead_score (0-100), lead_status (NEW|CONTACTED|QUALIFIED|CONSULTATION_BOOKED|CONVERTED|LOST),
budget, notes, assigned_to, source (WHATSAPP_AI|STAFF), created_at, updated_at}`

### GET /api/v1/leads
**Auth:** staff. Filters: `status`, `assigned_to`, `min_score`. Paginated.

### GET /api/v1/leads/{lead_id}
**Auth:** staff.

### POST /api/v1/leads
**Auth:** staff. Returns 201.
```json
{ "customer_id": "…", "conversation_id": "…", "service_interest": "Hair patches",
  "purchase_intent": "HIGH", "lead_score": 70, "notes": "Wants Khammam visit" }
```
Returns 404 if the customer or conversation is unknown, and 409 if that conversation already has a lead (one lead per conversation). Only record a `budget` the customer actually stated. The AI never infers one.

### PATCH /api/v1/leads/{lead_id}
**Auth:** staff. Accepts any `LeadUpdate` field, including `lead_status`. Audited.

### POST /api/v1/leads/{lead_id}/assign
**Auth:** staff. Body `{"staff_id": "…"}`. Returns 404 if that staff user is unknown or inactive.

---

## 7. Business information

### GET /api/v1/business
**Auth:** staff. Returns `{id, business_name, description, website, secondary_website, contact_email, business_status, verification_status, …}`.

### GET /api/v1/branches
**Auth:** staff. Returns a list of `BranchRead`, which includes the address, phone and hours, each with its own verification status (`address_verification_status`, `phone_verification_status`, `hours_verification_status`), plus `verification_notes`.

### PATCH /api/v1/branches/{branch_id}
**Auth:** admin. Use it to correct or verify branch facts.
```json
{ "opening_hours": {"monday_to_sunday": {"open": "09:00", "close": "19:00"}},
  "hours_verification_status": "VERIFIED_BY_OWNER" }
```
The AI states a branch fact as confirmed only when its status is `VERIFIED_OFFICIAL` or `VERIFIED_BY_OWNER`. Allowed status values are `VERIFIED_OFFICIAL`, `VERIFIED_BY_OWNER`, `THIRD_PARTY_REPORTED`, `UNCONFIRMED` and `OUTDATED`.

### GET /api/v1/services
**Auth:** staff. Lists active services as `ServiceRead` objects: name, category, description, target customer, benefits, procedure, maintenance, availability, `price_min`/`price_max`, `pricing_verified`, faqs, related services, branch availability, source and verification status. Unknown values are `null`.

### PATCH /api/v1/services/{service_id}
**Auth:** admin. The AI quotes a price only when **`pricing_verified=true`** and the service is verified.
```json
{ "price_min": 15000, "price_max": 30000, "pricing_verified": true, "verification_status": "VERIFIED_BY_OWNER" }
```

---

## 8. Knowledge base

### GET /api/v1/knowledge
**Auth:** staff. Filters: `category`, `active`. Paginated `KnowledgeDocumentRead` `{id, title, content, category, source, verification_status, active, created_at, updated_at}`.

### POST /api/v1/knowledge
**Auth:** admin. Creates a document, or updates the one with the same title, and re-chunks and re-embeds it when the content changed. Returns 201.
```json
{ "title": "Maintenance guidance", "content": "....", "category": "maintenance",
  "source": "Owner, 2026-12", "verification_status": "VERIFIED_BY_OWNER", "ingest": true }
```

### POST /api/v1/knowledge/ingest
**Auth:** admin. Body `{"document_ids": ["…"]}` is optional. Without it, every active document is re-ingested.
→ `{"documents": 24, "chunks": 31, "embedding_provider": "hash-v1"}`

### POST /api/v1/knowledge/search
**Auth:** staff. Lets you test retrieval.
```json
{ "query": "hair patch for men", "top_k": 5, "verified_only": false }
```
→ a list of `{document_id, title, category, content, score, verification_status, source}`.

---

## 9. Campaigns (disabled by default)

`CampaignRead`: `{id, name, template_name, template_language, category (MARKETING|UTILITY|AUTHENTICATION),
status (DRAFT|APPROVED|RUNNING|PAUSED|COMPLETED|CANCELLED), created_by, approved_by, approved_at, scheduled_at,
started_at, completed_at, created_at, notes}`

### GET /api/v1/campaigns
**Auth:** staff. Paginated.

### POST /api/v1/campaigns
**Auth:** staff. Drafts a campaign and returns 201.
```json
{ "name": "Dec follow-up", "template_name": "h2h_followup", "template_language": "en",
  "category": "MARKETING", "customer_ids": ["…", "…"], "scheduled_at": null }
```
→ `CampaignRead` plus `eligible_recipients` and `excluded_recipients`, for example `{"SKIPPED_OPT_OUT": 2, "SKIPPED_NO_CONSENT": 5}`.

Only customers with `OPTED_IN` consent who have not opted out are eligible. If none are eligible, the request returns **422 `no_eligible_recipients`** and the campaign is blocked. Unknown customer IDs return 422.

### GET /api/v1/campaigns/{campaign_id}
**Auth:** staff. Returns `CampaignRead` plus `recipient_counts`.

### POST /api/v1/campaigns/{campaign_id}/approve
**Auth:** admin. The campaign must be DRAFT, and the template must exist in Meta, be APPROVED and match the campaign category. Otherwise the request returns 422.

### POST /api/v1/campaigns/{campaign_id}/start
**Auth:** admin. Requires `CAMPAIGNS_ENABLED=true` (otherwise **422 `campaigns_disabled`**) and a campaign that is APPROVED or PAUSED (otherwise 409). The worker then sends at `CAMPAIGN_SEND_INTERVAL_SECONDS` intervals and re-checks each customer's consent at send time.

### POST /api/v1/campaigns/{campaign_id}/pause
**Auth:** admin. The campaign must be RUNNING. The worker stops mid-batch.

Every campaign action is written to `audit_logs`.

---

## 10. AI administration

### GET /api/v1/ai/status
**Auth:** staff.
```json
{ "llm": {"provider": "nvidia", "model": "mistralai/mistral-large-4-1t-a52b", "mock": false},
  "jev": {"enabled": true, "model": "jev-latest"}, "whatsapp": {"mock": true},
  "embeddings": "hash-v1", "prompt_version": "h2h-support-v4",
  "runtime_settings": { "ai_auto_reply_enabled": true, "intent_confidence_threshold": 0.4, "...": "..." } }
```

### GET /api/v1/ai/usage?days=7
**Auth:** staff. Aggregates `ai_interaction_logs` per provider and operation.
```json
{ "since": "…", "providers": [ { "provider": "jev", "operation": "decide", "calls": 120,
  "success_rate": 0.99, "avg_latency_ms": 640.2, "input_tokens": 170000, "output_tokens": 63000 } ] }
```

### POST /api/v1/ai/test
**Auth:** admin. Runs the full AI pipeline as a dry run: decisions, RAG, LLM and validation. **Nothing is sent.**
```json
{ "message": "hair patch price entha?", "history": [], "language": null }
```
→ `OrchestrationResult` `{action: "preview"|"escalated"|"suppressed", reply_text, decisions{intent, lead, escalation,
safety, provider}, validation_issues, knowledge_sources, prompt_version}`

### POST /api/v1/ai/reprocess/{message_id}
**Auth:** admin. Body `{"send": false}` (the default) runs a dry run. With `send: true` it re-runs the AI on an inbound message and sends the reply, unless a reply was already sent, in which case it returns **409 `already_replied`**. It respects the current automation mode. Audited.

### GET /api/v1/ai/settings
**Auth:** staff. Returns `{"values": {...}}`.

### POST /api/v1/ai/settings
**Auth:** admin. Runtime overrides, stored in the database and audited:
```json
{ "ai_auto_reply_enabled": true, "intent_confidence_threshold": 0.4, "escalation_probability_threshold": 0.6,
  "safety_block_threshold": 0.7, "takeover_on_business_app_reply": true, "human_takeover_auto_release_minutes": 0 }
```

---

## 11. Admin

### GET /api/v1/admin/webhooks
**Auth:** admin. Filters: `status` (`RECEIVED|PROCESSING|PROCESSED|IGNORED|FAILED|DEAD`), `event_type`. Paginated
`{id, deduplication_key, event_type, phone_number_id, message_id, processing_status, retry_count, error, received_at, processed_at}`.

### GET /api/v1/admin/webhooks/{event_id}
**Auth:** admin. Returns the summary plus `waba_id`, `customer_wa_id` and the stored `payload`.

### POST /api/v1/admin/webhooks/{event_id}/retry
**Auth:** admin. Works only for `FAILED` or `DEAD` events; anything else returns 409. It resets the event to RECEIVED and re-enqueues it. A retry never sends a duplicate reply.

### GET /api/v1/admin/users
**Auth:** admin. Lists staff users.

### POST /api/v1/admin/users
**Auth:** admin. Creates a user and returns 201.
```json
{ "email": "staff@h2h.example", "full_name": "Staff One", "password": "Str0ng-Passw0rd!", "role": "STAFF" }
```
The password needs at least 12 characters and 3 of the 4 character classes. A duplicate email returns 409.

### PATCH /api/v1/admin/users/{user_id}
**Auth:** admin. Body `{full_name?, role?, active?}`. Changing the role or deactivating the user revokes their existing tokens.
