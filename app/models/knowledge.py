from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import VerificationStatus
from app.models.base import (
    Base,
    CreatedAtMixin,
    Embedding,
    JSONType,
    TimestampMixin,
    UUIDPkMixin,
)


class KnowledgeDocument(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_documents"

    title: Mapped[str] = mapped_column(String(255), unique=True)
    content: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(80), index=True)
    source: Mapped[str | None] = mapped_column(String(500))
    verification_status: Mapped[str] = mapped_column(
        String(30), default=VerificationStatus.UNCONFIRMED.value, index=True
    )
    content_hash: Mapped[str | None] = mapped_column(String(64))
    # Language of the content: en, te, te-Latn, hi, hi-Latn (multilingual retrieval / audits).
    language: Mapped[str] = mapped_column(String(10), default="en", server_default="en", index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class KnowledgeChunk(UUIDPkMixin, CreatedAtMixin, Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (UniqueConstraint("document_id", "chunk_index", name="uq_chunk_position"),)

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(Embedding())
    embedding_model: Mapped[str | None] = mapped_column(String(120), index=True)
    # "metadata" is reserved by SQLAlchemy declarative; the DB column is still named metadata.
    chunk_metadata: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)
