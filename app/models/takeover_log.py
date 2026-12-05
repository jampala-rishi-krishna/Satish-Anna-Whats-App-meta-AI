from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, UUIDPkMixin


class HumanTakeoverLog(UUIDPkMixin, CreatedAtMixin, Base):
    __tablename__ = "human_takeover_logs"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    staff_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("staff_users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(40))
    previous_mode: Mapped[str] = mapped_column(String(20))
    new_mode: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(Text)
