# Meta WhatsApp Cloud API Setup

This backend **never** registers, deregisters, migrates or onboards phone numbers. Every step below is a
manual, explicit action in Meta's tools. Nothing is connected to Meta until real credentials are set and Meta has
verified a public HTTPS callback URL.

## 1. Credentials and where to find them

| Variable | Where |
|---|---|
| `META_APP_ID` | developers.facebook.com → My Apps → your app → App settings → Basic → **App ID** |
| `META_APP_SECRET` | Same page → **App secret** → Show. Used to verify `X-Hub-Signature-256`. |
| `META_PHONE_NUMBER_ID` | App → WhatsApp → API Setup (or WhatsApp Manager → Phone numbers) → **Phone number ID** (not the phone number itself) |
| `META_WABA_ID` | App → WhatsApp → API Setup → **WhatsApp Business Account ID**. Needed for template validation. |
| `META_ACCESS_TOKEN` | Business Settings → Users → System users → create an Admin system user → assign the app and the WABA → Generate token with `whatsapp_business_messaging` and `whatsapp_business_management`. Use a **permanent system-user token**, not the 24-hour test token. |
| `META_API_VERSION` | Graph API version, for example `v22.0`. Check Meta's changelog for the current supported version. |
| `META_VERIFY_TOKEN` | A secret you invent (see step 2). |

Put these values only in `.env` or your deployment secret store, never in git.

## 2. Create the verify token

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```
Set the result as `META_VERIFY_TOKEN` in `.env`, and enter the same value in the Meta dashboard.

## 3. Configure the webhook

1. Deploy with HTTPS (see [DEPLOYMENT.md](DEPLOYMENT.md)). Meta requires a valid public certificate.
2. App dashboard → WhatsApp → **Configuration** → Webhook → Edit:
   - **Callback URL:** `https://YOUR_PUBLIC_DOMAIN/webhooks/whatsapp`
   - **Verify token:** your `META_VERIFY_TOKEN`
3. Click **Verify and save**. Meta sends `GET /webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=…&hub.challenge=…`,
   and the backend echoes the challenge.
4. Under Webhook fields, **subscribe to `messages`**. This field covers inbound messages and delivery statuses.
5. For Coexistence numbers only (see section 6), also subscribe to `account_update`, `history`, `smb_app_state_sync`
   and `smb_message_echoes`.
6. Make sure the app is subscribed to the WABA:
   `POST https://graph.facebook.com/<VERSION>/<WABA_ID>/subscribed_apps` with the access token.

## 4. Test webhook verification

```bash
# expect: 12345
curl "https://YOUR_PUBLIC_DOMAIN/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=$META_VERIFY_TOKEN&hub.challenge=12345"
# expect: 403
curl -i "https://YOUR_PUBLIC_DOMAIN/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=1"
```

## 5. Test an inbound message

**Signed test request** (simulates Meta, works locally too):

```bash
BODY='{"object":"whatsapp_business_account","entry":[{"id":"WABA_ID","changes":[{"field":"messages","value":{"messaging_product":"whatsapp","metadata":{"display_phone_number":"15550000000","phone_number_id":"PHONE_ID"},"contacts":[{"profile":{"name":"Test"},"wa_id":"919999999999"}],"messages":[{"from":"919999999999","id":"wamid.TEST1","timestamp":"1764662400","type":"text","text":{"body":"hair patch price entha?"}}]}}]}]}'
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$META_APP_SECRET" | sed 's/^.* //')"
curl -X POST http://localhost:8000/webhooks/whatsapp \
  -H "Content-Type: application/json" -H "X-Hub-Signature-256: $SIG" --data-raw "$BODY"
# -> {"accepted":true,"events":1,"duplicates":0}   (sending again -> events 0, duplicates 1)
```

Then check `GET /api/v1/admin/webhooks` and `GET /api/v1/conversations` with an admin token. Without Meta credentials
the reply goes to the **mock** client: it is stored with a `mock.wamid…` ID and is not delivered.

**Real test:** in API Setup, add your own number as a test recipient, send a WhatsApp message to the business number,
and watch the logs (`docker compose logs -f api worker`).

## 6. Number onboarding: three different paths

H2H currently uses the number in the **WhatsApp Business mobile app** and wants to keep the app for staff and calls.

### 6.1 Standard Cloud API registration (new or unused number)
Add a number that is **not** on any WhatsApp app in WhatsApp Manager, verify it by SMS or voice, register it
(`POST /<PHONE_NUMBER_ID>/register` with a PIN), and set its display name. Use this for a fresh number only.

### 6.2 Existing-number Coexistence onboarding (preferred for H2H, if eligible)
Meta calls this "Onboard WhatsApp Business app users", sometimes referred to as Coexistence. The same number
stays usable in the WhatsApp Business app **and** the Cloud API.
- It is done through **Embedded Signup** (a Tech Provider/partner flow or Meta's own flow) with the business owner scanning a QR code
  from the app. Meta announced that Embedded Signup v2 and v3 are deprecated from **15 October 2026**, so check the
  currently supported version (v4 or later) in Meta's docs before onboarding.
- Requirements and limits reported in Meta's documentation at the time of writing (verify before onboarding):
  - WhatsApp Business app **version 2.24.17 or later**.
  - The number has a fixed **throughput of 20 messages per second**.
  - Chat history import covers about **180 days**. Contacts and history must be synced **within 24 hours** of onboarding,
    each sync can run only once, and if you miss the window the business has to offboard and redo it.
  - **Group chats are not synced.** Calls, broadcast lists, disappearing and view-once messages, and live location
    are not supported through the Cloud API. Unsupported companion devices do not trigger webhooks.
  - Messages sent from the Business app **do not open or affect Cloud API customer-service windows** or pricing.
  - Check status with `GET /<PHONE_NUMBER_ID>?fields=is_on_biz_app,platform_type`.
- Subscribe to `smb_message_echoes`, `history`, `smb_app_state_sync` and `account_update`. This backend stores staff
  replies from the app and, by default, switches that conversation to HUMAN_ACTIVE
  (`TAKEOVER_ON_BUSINESS_APP_REPLY`). Do not assume every app action produces a webhook. Test with real traffic.
- **Eligibility is not guaranteed.** Confirm with Meta or your provider before planning on it.

### 6.3 Standard number migration (NOT recommended unless explicitly approved)
This moves the number fully to the Cloud API and **removes it from the WhatsApp Business app** (no more app chats
or app calls on that number). The backend never triggers it. It needs explicit written approval from the owner.

## 7. Production number checklist

1. Display name approved, business verification complete, and a payment method set in WhatsApp Manager (needed for templates and business-initiated messages).
2. Permanent system-user token in `META_ACCESS_TOKEN`, plus the correct `META_PHONE_NUMBER_ID` and `META_WABA_ID`.
3. `APP_ENV=production`, with `WHATSAPP_MOCK_MODE` unset or false. Startup fails if critical Meta values are missing.
4. Webhook verified, `messages` subscribed (plus the Coexistence fields if applicable), and the app subscribed to the WABA.
5. Create and approve the message templates you need (for follow-ups outside the 24-hour window and campaigns) in WhatsApp Manager.
6. Keep `CAMPAIGNS_ENABLED=false` until consent records and templates have been reviewed.
7. Run `GET /health/providers` (admin), which checks the phone number via the Graph API.
