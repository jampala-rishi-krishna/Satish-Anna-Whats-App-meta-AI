from __future__ import annotations

import uuid

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Customer
from app.models.base import utcnow
from app.utils.idempotency import insert_ignore_conflict


class CustomerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, customer_id: uuid.UUID) -> Customer | None:
        return await self.session.get(Customer, customer_id)

    async def get_by_wa_id(self, wa_id: str) -> Customer | None:
        return await self.session.scalar(select(Customer).where(Customer.whatsapp_id == wa_id))

    async def get_or_create(self, wa_id: str, profile_name: str | None = None) -> Customer:
        """Concurrency-safe upsert keyed on the unique whatsapp_id."""
        now = utcnow()
        await insert_ignore_conflict(
            self.session,
            Customer.__table__,  # type: ignore[arg-type]
            {
                "id": uuid.uuid4(),
                "whatsapp_id": wa_id,
                "phone_number": wa_id,
                "customer_name": profile_name,
                "consent_status": "UNKNOWN",
                "created_at": now,
                "updated_at": now,
            },
            ["whatsapp_id"],
        )
        customer = await self.get_by_wa_id(wa_id)
        assert customer is not None
        if profile_name and not customer.customer_name:
            customer.customer_name = profile_name[:255]
        return customer

    def list_query(self, search: str | None = None, consent: str | None = None) -> Select[tuple[Customer]]:
        stmt = select(Customer).order_by(Customer.created_at.desc())
        if search:
            like = f"%{search.strip()[:64]}%"
            stmt = stmt.where(or_(Customer.whatsapp_id.like(like), Customer.customer_name.ilike(like)))
        if consent:
            stmt = stmt.where(Customer.consent_status == consent)
        return stmt
