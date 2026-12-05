"""Runtime-tunable AI settings: env defaults overlaid with `app_settings` rows."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import AppSetting

TUNABLE_KEYS = (
    "ai_auto_reply_enabled",
    "intent_confidence_threshold",
    "escalation_probability_threshold",
    "safety_block_threshold",
    "takeover_on_business_app_reply",
    "human_takeover_auto_release_minutes",
)


@dataclass(slots=True)
class RuntimeSettings:
    ai_auto_reply_enabled: bool
    intent_confidence_threshold: float
    escalation_probability_threshold: float
    safety_block_threshold: float
    takeover_on_business_app_reply: bool
    human_takeover_auto_release_minutes: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


async def load_runtime_settings(session: AsyncSession, settings: Settings) -> RuntimeSettings:
    values: dict[str, Any] = {key: getattr(settings, key) for key in TUNABLE_KEYS}
    rows = (await session.execute(select(AppSetting).where(AppSetting.key.in_(TUNABLE_KEYS)))).scalars().all()
    for row in rows:
        values[row.key] = row.value
    return RuntimeSettings(**values)


async def update_runtime_settings(
    session: AsyncSession, updates: dict[str, Any], actor_id: uuid.UUID | None
) -> None:
    for key, value in updates.items():
        if key not in TUNABLE_KEYS or value is None:
            continue
        row = await session.get(AppSetting, key)
        if row is None:
            session.add(AppSetting(key=key, value=value, updated_by=actor_id))
        else:
            row.value, row.updated_by = value, actor_id
    await session.commit()
