# Security

## Secrets

- Real keys live **only** in `backend/.env` (gitignored, `chmod 600`) or a deployment secret store. Do not put them in
  code, docs, tests, Docker images or logs. `.env.example` contains placeholders only.
- **Action required:** the NVIDIA NIM API key and the TypeSafe (Jev) API key used during development were pasted into a
  chat session, and a second NVIDIA key appeared in sample code. **Rotate all of them** (NVIDIA build console, TypeSafe
  dashboard) before production and update `.env`. Rotate any Meta token that has been shared the same way.
- Production startup fails if `SECRET_KEY` or `JWT_SECRET_KEY` are defaults or shorter than 32 characters, if the DB is SQLite,
  if Meta, LLM or Jev credentials are missing, if `DEBUG=true`, or if mock providers are forced.

## Authentication and authorization

- Staff log in with email and password and receive a **JWT access token (30 minutes)** and a **refresh token (7 days)**,
  both HS256 and signed with `JWT_SECRET_KEY`. Tokens carry `type`, `role`, `ver`, `jti`, `iat`, `exp` and `iss`.
- **Revocation:** each user has a `token_version`. `POST /auth/logout-all`, a role change or deactivation increments it,
  which invalidates every existing token.
- Passwords are hashed with **Argon2id** (pwdlib). They must be at least 12 characters and include 3 of the 4 character classes.
  Login uses the same generic error and a dummy hash check for unknown emails, so it does not reveal which accounts exist.
- **No default administrator.** Create the first admin with `python scripts/bootstrap_admin.py` (interactive prompt,
  or `ADMIN_EMAIL` / `ADMIN_PASSWORD` environment variables for automation). Additional users are created via `/api/v1/admin/users`.

### RBAC matrix

| Capability | STAFF | ADMIN |
|---|---|---|
| Read conversations, messages, customers, leads, business, knowledge, AI status/usage/settings | ✔ | ✔ |
| Takeover / release / pause / resume / close, send staff messages | ✔ | ✔ |
| Edit customers, consent, leads; draft campaigns | ✔ | ✔ |
| Verify branch/service facts, manage knowledge, ingest | ✖ | ✔ |
| Approve / start / pause campaigns | ✖ | ✔ |
| AI test / reprocess / settings, provider health | ✖ | ✔ |
| Webhook admin, staff user management | ✖ | ✔ |

## Webhook security

- `X-Hub-Signature-256` is verified as an HMAC-SHA256 of the **raw body** using `META_APP_SECRET`, compared in constant time.
  An invalid signature returns 403. The secret is mandatory in production.
- The verify token is compared in constant time.
- Replays and duplicate deliveries are neutralised by unique dedup keys on events and messages, and by outbound idempotency keys.

## Transport and HTTP hardening

- HTTPS terminates at Caddy. HSTS is added in production.
- Security headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy`, `Cross-Origin-Opener-Policy`.
- **Rate limiting** per client IP: 120 requests/minute for the API and webhook (`RATE_LIMIT_PER_MINUTE`) and 10/minute for login.
  Uses Redis when available and in-memory counters otherwise.
- **Request size limit:** 1 MiB by default (`MAX_REQUEST_BODY_BYTES`), checked against both Content-Length and the streamed body.
- CORS is restricted to `CORS_ORIGINS`, with only the methods and headers the API uses.
- OpenAPI and docs are disabled in production.
- Input is validated by Pydantic schemas. All SQL goes through SQLAlchemy parameter binding (no string SQL with user input).
- Errors never expose stack traces, SQL or provider messages. Unhandled errors return `internal_error` with a `request_id`.

## Logging, privacy and audit

- Logs are JSON with request and correlation IDs. Keys matching password, secret, token, api_key, authorization or cookie
  are redacted, Bearer tokens are masked, and long digit sequences (phone numbers) are masked.
- `ai_interaction_logs` store decisions, latency, tokens and a short response summary, never prompts or secrets.
  Phone-like numbers are masked before any history is sent to the LLM or Jev.
- `audit_logs` record logins, consent changes, mode changes, staff messages, fact verifications, knowledge changes,
  campaign actions, AI settings, reprocessing, webhook retries and user management.
- Data minimisation: only the WhatsApp ID, profile name, optional email, language and consent are stored. The assistant
  never asks for ID numbers, card or bank details, or medical records, and it flags such content when a customer volunteers it.

## Messaging compliance safeguards

- Free-form messages are only allowed inside the 24-hour customer-service window. Outside it, an APPROVED template is required.
- STOP and START keywords are honoured automatically. Opt-outs are excluded from campaigns and re-checked at send time.
- Campaigns are **disabled by default** (`CAMPAIGNS_ENABLED=false`) and require admin approval, a template that is APPROVED
  and matches the category, opted-in recipients, audit logs and a rate-limited sender.
- AI outputs can never approve or start campaigns, make financial promises, or change records beyond intent and lead tracking.

## Reporting

Report suspected vulnerabilities privately to the H2H technical owner. Do not open public issues that contain secrets or customer data.
