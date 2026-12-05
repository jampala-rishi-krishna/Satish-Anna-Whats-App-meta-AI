"""Meta webhook X-Hub-Signature-256 verification."""

from __future__ import annotations

import hashlib
import hmac


def compute_signature(raw_body: bytes, app_secret: str) -> str:
    return "sha256=" + hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()


def verify_signature(raw_body: bytes, signature_header: str | None, app_secret: str | None) -> bool:
    """Constant-time check of the HMAC-SHA256 of the *raw* request body."""
    if not app_secret or not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = compute_signature(raw_body, app_secret)
    return hmac.compare_digest(expected.encode(), signature_header.strip().encode())
