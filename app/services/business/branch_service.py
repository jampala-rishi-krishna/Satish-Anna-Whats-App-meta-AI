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
            if b.address and not _is_verified(b.address_verification_status):
                summary += " (please confirm with our team before visiting)"
            if b.phone_number and _is_verified(b.phone_verification_status):
                summary += f". Phone: {b.phone_number}"
            facts.branch_summaries.append(summary)
            lines.append(f"### Branch: {b.branch_name}")
            if b.address:
                if _is_verified(b.address_verification_status):
                    lines.append(f"- Address (confirmed): {b.address}")
                else:
                    lines.append(f"- Address (as listed, NOT owner-confirmed; may share but advise customer to "
                                 f"confirm with the team before visiting): {b.address}")
            if b.phone_number and _is_verified(b.phone_verification_status):
                lines.append(f"- Phone (confirmed): {b.phone_number}")
                for number in b.phone_number.split(","):
                    digits = "".join(_DIGITS.findall(number))
                    if digits:
                        facts.verified_phone_digits.add(digits[-10:])
            else:
                lines.append("- Phone: NOT CONFIRMED. Do not give any phone number for this branch; say the team "
                             "will share contact details.")
            hours = _hours_text(b.opening_hours)
            if hours and _is_verified(b.hours_verification_status):
                lines.append(f"- Opening hours (confirmed): {hours}")
                facts.verified_hours_text.append(hours)
            else:
                lines.append("- Opening hours: NOT CONFIRMED. Do not state any timings; offer to have the team "
                             "confirm them.")
        facts.prompt_block = "\n".join(lines)
        return facts
