"""Template validation helpers (templates must be APPROVED in WhatsApp Manager)."""

from __future__ import annotations

import time
from typing import Any

from app.core.exceptions import PolicyViolationError, ProviderError
from app.services.whatsapp.client import WhatsAppClient

_CACHE_TTL_SECONDS = 300
_cache: dict[tuple[str, str | None], tuple[float, dict[str, Any] | None]] = {}


async def validate_template(
    client: WhatsAppClient,
    template_name: str,
    language: str | None = None,
    expected_category: str | None = None,
) -> dict[str, Any]:
    """Ensure the template exists, is APPROVED and (optionally) matches the category.

    Raises PolicyViolationError otherwise. Results are cached briefly to respect rate limits.
    """
    key = (template_name, language)
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < _CACHE_TTL_SECONDS:
        template = cached[1]
    else:
        try:
            template = await client.get_template(template_name, language)
        except ProviderError as exc:
            raise PolicyViolationError(
                f"Could not validate template '{template_name}' with Meta", code="template_unverifiable"
            ) from exc
        _cache[key] = (time.monotonic(), template)
    if not template:
        raise PolicyViolationError(f"Template '{template_name}' not found", code="template_not_found")
    if str(template.get("status", "")).upper() != "APPROVED":
        raise PolicyViolationError(
            f"Template '{template_name}' is not approved (status={template.get('status')})",
            code="template_not_approved",
        )
    if expected_category and str(template.get("category", "")).upper() != expected_category.upper():
        raise PolicyViolationError(
            f"Template category {template.get('category')} does not match {expected_category}",
            code="template_category_mismatch",
        )
    return template


def clear_template_cache() -> None:
    _cache.clear()
