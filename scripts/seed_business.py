"""Seed H2H business, branches and services (idempotent; never overwrites owner edits).

Usage: python scripts/seed_business.py
"""

from __future__ import annotations

import asyncio

import _bootstrap  # noqa: F401
from sqlalchemy import func, select

from app.database.init_db import seed_business
from app.database.session import dispose_engine, get_session_factory
from app.models import Branch, ProductService


async def main() -> None:
    try:
        async with get_session_factory()() as session:
            business = await seed_business(session)
            branches = await session.scalar(select(func.count()).select_from(Branch))
            services = await session.scalar(select(func.count()).select_from(ProductService))
            print(f"Seeded business '{business.business_name}': {branches} branches, {services} services.")
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
