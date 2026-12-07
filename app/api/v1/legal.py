"""Public pages: legal pages required by Meta, and the Embedded Signup landing page (/onboard)."""

import html

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.core.logging import get_logger

logger = get_logger(__name__)
router = APIRouter(tags=["legal"])

_STYLE = (
    "body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:760px;margin:40px auto;"
    "padding:0 20px;line-height:1.6;color:#1f2933}h1{font-size:1.8rem}h2{font-size:1.2rem;margin-top:1.6rem}"
    "a{color:#0b6e4f}footer{margin-top:2.5rem;font-size:.9rem;color:#616e7c}"
)
_CONTACT = (
    "<p><strong>HAIR 2 HAIR STUDIO</strong> (H2H Hair 2 Hair Studio)<br>"
    "Shop No. 90, 1st Floor, beside Sai Baba Temple, Gaddiannaram, Lalitha Nagar, Dilsukhnagar, "
    "Hyderabad, Telangana 500060, India<br>"
    "Email: <a href=\"mailto:info@hair2hair.in\">info@hair2hair.in</a> · Phone / WhatsApp: +91 81219 99243</p>"
)


def _page(title: str, body: str) -> HTMLResponse:
    html = (
        f"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>{title} | H2H Hair 2 Hair "
        f"Studio</title><style>{_STYLE}</style></head><body><h1>{title}</h1>{body}"
        f"<footer>Last updated: 7 December 2026</footer></body></html>"
    )
    return HTMLResponse(html)


@router.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
async def privacy() -> HTMLResponse:
    return _page("Privacy Policy", f"""
<p>This policy explains how HAIR 2 HAIR STUDIO ("H2H", "we") handles information when you contact us on
WhatsApp, including through our automated assistant ("Satish Anna AI Assistant").</p>
<h2>Information we collect</h2>
<ul>
<li>Your WhatsApp phone number and profile name, provided by WhatsApp when you message us.</li>
<li>The messages you send us and our replies.</li>
<li>Details you choose to share, such as your name, preferred branch, the service you are interested in and a
preferred visit time.</li>
</ul>
<h2>How we use it</h2>
<ul>
<li>To answer your questions about our services, branches and timings.</li>
<li>To arrange consultations and appointments and to follow up on your enquiry.</li>
<li>To improve the quality of our replies and customer service.</li>
</ul>
<p>We do not sell your information. We do not use it for advertising outside our own customer service.</p>
<h2>Automated replies</h2>
<p>Some replies are generated automatically by an AI assistant. Our staff can see conversations and may reply
personally. The assistant does not give medical advice.</p>
<h2>Who processes your information</h2>
<p>Messages are delivered through the WhatsApp Business Platform (Meta Platforms). To generate replies, message
text may be processed by our technology providers (cloud hosting and an AI language model provider) under
confidentiality obligations and only for providing this service.</p>
<h2>Retention</h2>
<p>We keep conversation records only as long as needed to serve you and meet legal obligations, and then delete
them.</p>
<h2>Your choices</h2>
<ul>
<li>Reply <strong>STOP</strong> to stop receiving messages from us.</li>
<li>To access, correct or delete your information, email us or send a WhatsApp message asking for deletion.
See <a href="/data-deletion">Data deletion</a>.</li>
</ul>
<h2>Contact</h2>
{_CONTACT}
""")


@router.get("/terms", response_class=HTMLResponse, include_in_schema=False)
async def terms() -> HTMLResponse:
    return _page("Terms of Service", f"""
<p>By messaging HAIR 2 HAIR STUDIO on WhatsApp you agree to these terms.</p>
<ul>
<li>Our WhatsApp assistant gives general information about our services, branches and timings. Prices,
product suitability and availability are confirmed by our staff during consultation.</li>
<li>The assistant does not provide medical advice. For hair-loss causes or scalp conditions, please consult a
doctor or dermatologist.</li>
<li>Appointments are confirmed only when our team confirms the time with you.</li>
<li>Please do not send sensitive personal documents or payment details over WhatsApp.</li>
</ul>
<h2>Contact</h2>
{_CONTACT}
""")


@router.get("/data-deletion", response_class=HTMLResponse, include_in_schema=False)
async def data_deletion() -> HTMLResponse:
    return _page("Data deletion", f"""
<p>You can ask us to delete the information we hold about you at any time:</p>
<ol>
<li>Send a WhatsApp message to +91 81219 99243 saying "Delete my data", or email
<a href="mailto:info@hair2hair.in">info@hair2hair.in</a> from any address with your WhatsApp number.</li>
<li>We will delete your conversation history and contact details from our assistant's records within 30 days
and confirm by reply.</li>
</ol>
<h2>Contact</h2>
{_CONTACT}
""")


@router.get("/onboard", response_class=HTMLResponse, include_in_schema=False)
async def onboard(request: Request) -> HTMLResponse:
    """Landing page for Meta-hosted Embedded Signup. Logs non-secret IDs; never shows or logs the auth code."""
    params = dict(request.query_params)
    safe = {k: v for k, v in params.items() if k not in {"code", "access_token", "token"}}
    logger.info("embedded_signup_redirect", extra={"params": safe, "has_code": "code" in params})
    error = params.get("error") or params.get("error_message") or params.get("error_reason")
    ids = "".join(
        f"<li><strong>{k}</strong>: {html.escape(v)}</li>" for k, v in safe.items()
        if k in {"waba_id", "phone_number_id", "business_id", "state"}
    )
    if error:
        body = (f"<p>Meta returned an error: <strong>{html.escape(error)}</strong></p>"
                "<p>Please take a screenshot of this page and send it to the developer.</p>")
        return _page("Connection not completed", body)
    body = ("<p>✅ Your WhatsApp number has been connected to the H2H assistant.</p>"
            "<p>Keep using the WhatsApp Business app on your phone as normal. You can close this page.</p>"
            + (f"<ul>{ids}</ul>" if ids else ""))
    return _page("WhatsApp connected", body)
