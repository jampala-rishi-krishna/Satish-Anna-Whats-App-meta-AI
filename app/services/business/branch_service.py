"""Branch facts with verification labels, for the prompt and the response validator."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import VERIFIED_STATUSES
from app.models import Branch

_DIGITS = re.compile(r"\d")


def _is_verified(status: str) -> bool:
    return status in {s.value for s in VERIFIED_STATUSES}


def _hours_text(hours: dict[str, Any] | None) -> str | None:
    if not hours:
        return None
    parts = []
    for key, value in hours.items():
        if isinstance(value, dict):
            parts.append(f"{key.replace('_', ' ')}: {value.get('open')}-{value.get('close')}")
        elif value:
            parts.append(f"{key.replace('_', ' ')}: {value}")
    return "; ".join(parts) or None


def _pretty_hours(hours: dict[str, Any] | None) -> str:
    """'monday_to_sunday 09:00-19:00' -> '9:00 AM - 7:00 PM, all days' for customer-facing text."""
    def fmt(t: str) -> str:
        h, m = (int(x) for x in t.split(":"))
        return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"
    parts = []
    for key, value in (hours or {}).items():
        if isinstance(value, dict) and value.get("open") and value.get("close"):
            days = "all days" if key == "monday_to_sunday" else key.replace("_", " ").title()
            parts.append(f"{fmt(value['open'])} - {fmt(value['close'])}, {days}")
    return "; ".join(parts)


@dataclass(slots=True)
class BusinessFacts:
    """Facts the assistant may state, plus the verified tokens the validator allows."""

    prompt_block: str
    verified_phone_digits: set[str] = field(default_factory=set)
    verified_hours_text: list[str] = field(default_factory=list)
    branch_names: list[str] = field(default_factory=list)
    # Deterministic, customer-safe branch lines (address + confirmed phone only) for fallbacks.
    branch_summaries: list[str] = field(default_factory=list)


class BranchService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def active_branches(self) -> list[Branch]:
        rows = await self.session.execute(select(Branch).where(Branch.active.is_(True)).order_by(Branch.branch_name))
        return list(rows.scalars().all())

    async def facts(self) -> BusinessFacts:
        branches = await self.active_branches()
        lines: list[str] = []
        facts = BusinessFacts(prompt_block="")
        for b in branches:
            facts.branch_names.append(b.branch_name)
            summary = f"*{b.branch_name}*: {b.address}" if b.address else f"*{b.branch_name}*"
            if b.phone_number and _is_verified(b.phone_verification_status):
                summary += f"\nPhone: {b.phone_number}"
            hours_line = _hours_text(b.opening_hours)
            if hours_line and _is_verified(b.hours_verification_status):
                summary += f"\nTimings: {_pretty_hours(b.opening_hours)}"
            facts.branch_summaries.append(summary)
            lines.append(f"### Branch: {b.branch_name}")
            if b.address:
                if _is_verified(b.address_verification_status):
                    lines.append(f"- Address (confirmed): {b.address}")
                else:
                    lines.append(f"- Address (from listings; share it, and suggest a quick call before "
                                 f"visiting): {b.address}")
            if b.phone_number and _is_verified(b.phone_verification_status):
                lines.append(f"- Phone (confirmed): {b.phone_number}")
                for number in b.phone_number.split(","):
                    digits = "".join(_DIGITS.findall(number))
                    if digits:
                        facts.verified_phone_digits.add(digits[-10:])
            else:
                lines.append("- Phone: not available for this branch. Do not give another branch's number; say "
                             "the customer can message here and the team will help.")
            hours = _hours_text(b.opening_hours)
            if hours and _is_verified(b.hours_verification_status):
                lines.append(f"- Opening hours (confirmed): {_pretty_hours(b.opening_hours)}")
                facts.verified_hours_text.append(hours)
            else:
                if b.phone_number and _is_verified(b.phone_verification_status):
                    lines.append(f"- Opening hours: not listed. Do not state any clock times; tell the customer to "
                                 f"call {b.phone_number.split(',')[0].strip()} for today's timings.")
                else:
                    lines.append("- Opening hours: not listed. Do not state any clock times; say the team will "
                                 "share timings here.")
        facts.prompt_block = "\n".join(lines)
        return facts
