"""Check configured providers (LLM, Jev, WhatsApp) without printing any secrets.

Usage: python scripts/check_providers.py [--generate]
  --generate  also sends one tiny prompt to the LLM (costs a request)
"""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

import _bootstrap  # noqa: F401

from app.core.config import get_settings
from app.services.ai.groq_client import build_llm_provider
from app.services.ai.jev_client import JevClient
from app.services.whatsapp.client import build_whatsapp_client


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--generate", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    llm, jev, wa = build_llm_provider(settings), JevClient(settings), build_whatsapp_client(settings)
    llm_info: dict[str, Any] = {"configured_provider": settings.llm_provider, "using_mock": settings.use_llm_mock,
                                **await llm.health_check()}
    if args.generate:
        try:
            reply = await llm.generate_reply([{"role": "user", "content": "Reply with the single word: OK"}])
            llm_info["sample_reply"] = reply.text[:80]
            llm_info["latency_ms"] = reply.latency_ms
        except Exception as exc:
            llm_info["generate_error"] = type(exc).__name__
    results = {
        "app_env": settings.app_env,
        "llm": llm_info,
        "jev": await jev.health_check(),
        "whatsapp": await wa.health_check(),
    }
    print(json.dumps(results, indent=2, default=str))
    # A provider that is intentionally not configured (e.g. Jev disabled) is not a failure.
    ok = all(v.get("ok", True) or v.get("configured") is False for v in results.values() if isinstance(v, dict))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
