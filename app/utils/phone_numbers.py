"""WhatsApp ID / phone number normalisation (digits-only E.164 without '+')."""

from __future__ import annotations

import re

_NON_DIGITS = re.compile(r"\D+")


def normalize_wa_id(value: str | None, default_country_code: str = "91") -> str | None:
    """Normalise to WhatsApp's wa_id form: country code + number, digits only.

    '+91 81219 99243' -> '918121999243'; a bare 10-digit Indian mobile gets '91' prepended.
    Returns None when the value cannot be a valid number.
    """
    if not value:
        return None
    digits = _NON_DIGITS.sub("", value)
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and default_country_code:
        digits = default_country_code + digits
    return digits if is_valid_wa_id(digits) else None


def is_valid_wa_id(value: str | None) -> bool:
    if not value:
        return False
    return value.isdigit() and 8 <= len(value) <= 15


def to_e164(wa_id: str) -> str:
    return "+" + wa_id
