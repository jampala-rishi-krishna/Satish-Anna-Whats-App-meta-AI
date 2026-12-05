"""Service catalogue queries and verified-price facts."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import VERIFIED_STATUSES
from app.models import ProductService


@dataclass(slots=True)
class PriceFacts:
    prompt_block: str
    verified_amounts: set[int] = field(default_factory=set)


class ServiceCatalog:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def active(self) -> list[ProductService]:
        rows = await self.session.execute(
            select(ProductService).where(ProductService.active.is_(True)).order_by(ProductService.category,
                                                                                   ProductService.service_name)
        )
        return list(rows.scalars().all())

    async def price_facts(self) -> PriceFacts:
        services = await self.active()
        verified = [
            s for s in services
            if s.pricing_verified and s.verification_status in {v.value for v in VERIFIED_STATUSES}
            and (s.price_min is not None or s.price_max is not None)
        ]
        facts = PriceFacts(prompt_block="")
        if not verified:
            facts.prompt_block = ("No verified prices exist for any service. NEVER state, estimate or range any "
                                  "price, fee or discount.")
            return facts
        lines = ["Verified price ranges (only these may be quoted; all others are unknown):"]
        for s in verified:
            lo, hi = s.price_min, s.price_max
            for amount in (lo, hi):
                if isinstance(amount, Decimal | int | float):
                    facts.verified_amounts.add(int(amount))
            if lo is not None and hi is not None and lo != hi:
                lines.append(f"- {s.service_name}: INR {int(lo)} to INR {int(hi)} (final quote after consultation)")
            else:
                lines.append(f"- {s.service_name}: INR {int(lo or hi or 0)} (final quote after consultation)")
        facts.prompt_block = "\n".join(lines)
        return facts

    async def names(self) -> list[str]:
        return [s.service_name for s in await self.active()]
