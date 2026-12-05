"""Knowledge ingestion: create/update documents, chunk them and store embeddings."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Sequence

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models import KnowledgeChunk, KnowledgeDocument
from app.repositories.knowledge import KnowledgeRepository
from app.services.knowledge.chunking import chunk_text
from app.services.knowledge.embeddings import EmbeddingProvider

logger = get_logger(__name__)


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class KnowledgeIngestionService:
    def __init__(self, session: AsyncSession, embedder: EmbeddingProvider) -> None:
        self.session = session
        self.embedder = embedder
        self.repo = KnowledgeRepository(session)

    async def upsert_document(
        self,
        *,
        title: str,
        content: str,
        category: str,
        source: str | None,
        verification_status: str,
        ingest: bool = True,
        language: str = "en",
    ) -> tuple[KnowledgeDocument, int]:
        """Create or update a document by title; re-ingests only when content changed."""
        doc = await self.repo.get_by_title(title)
        new_hash = content_hash(content)
        changed = True
        if doc is None:
            doc = KnowledgeDocument(title=title, content=content, category=category, source=source,
                                    verification_status=verification_status, content_hash=new_hash, active=True,
                                    language=language)
            self.session.add(doc)
            await self.session.flush()
        else:
            changed = doc.content_hash != new_hash
            doc.content, doc.category, doc.source = content, category, source
            doc.verification_status, doc.content_hash, doc.active = verification_status, new_hash, True
            doc.language = language
            if not changed:
                changed = doc.id in set(await self.stale_document_ids())
        chunks = await self.ingest_document(doc) if ingest and changed else 0
        return doc, chunks

    async def ingest_document(self, doc: KnowledgeDocument) -> int:
        pieces = chunk_text(f"# {doc.title}\n\n{doc.content}")
        vectors = await self.embedder.embed_documents(pieces) if pieces else []
        chunks = [
            KnowledgeChunk(
                id=uuid.uuid4(),
                document_id=doc.id,
                chunk_index=i,
                content=piece,
                embedding=vector,
                embedding_model=self.embedder.name,
                chunk_metadata={
                    "title": doc.title,
                    "category": doc.category,
                    "verification_status": doc.verification_status,
                    "source": doc.source,
                    "language": doc.language,
                    "embedding_dim": self.embedder.dim,
                },
            )
            for i, (piece, vector) in enumerate(zip(pieces, vectors, strict=True))
        ]
        await self.repo.replace_chunks(doc.id, chunks)
        return len(chunks)

    async def stale_document_ids(self) -> list[uuid.UUID]:
        """Active documents with missing chunks or chunks embedded by another model/dimension."""
        current = select(KnowledgeChunk.document_id).where(
            KnowledgeChunk.embedding_model == self.embedder.name, KnowledgeChunk.embedding.is_not(None))
        stale = select(KnowledgeDocument.id).where(
            KnowledgeDocument.active.is_(True), KnowledgeDocument.id.not_in(current))
        mixed = select(KnowledgeChunk.document_id).where(
            or_(KnowledgeChunk.embedding_model.is_(None), KnowledgeChunk.embedding_model != self.embedder.name,
                KnowledgeChunk.embedding.is_(None)))
        ids = set((await self.session.execute(stale)).scalars().all())
        ids |= set((await self.session.execute(mixed)).scalars().all())
        return list(ids)

    async def reembed_stale(self) -> tuple[int, int]:
        """Re-embed only documents whose chunks do not match the current embedder."""
        ids = await self.stale_document_ids()
        if not ids:
            return 0, 0
        return await self.ingest(ids)

    async def ingest(self, document_ids: Sequence[uuid.UUID] | None = None) -> tuple[int, int]:
        docs = await self.repo.documents(document_ids)
        total = 0
        for doc in docs:
            total += await self.ingest_document(doc)
        await self.session.commit()
        logger.info("knowledge_ingested", extra={"documents": len(docs), "chunks": total,
                                                 "embedder": self.embedder.name})
        return len(docs), total
