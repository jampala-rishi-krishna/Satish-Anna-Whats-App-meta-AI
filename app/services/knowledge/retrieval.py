"""Hybrid multilingual retrieval: vector similarity + keyword overlap, weighted by verification.

* Queries use `embed_query`; chunks were embedded with `embed_documents` (asymmetric models).
* Only chunks embedded by the *current* embedder (same `embedding_model` name, which encodes
  the dimension) are compared. Chunks from another model are ignored and counted so they can
  be re-embedded (`python scripts/seed_knowledge.py --reembed`). Dimensions never mix.
* PostgreSQL pre-selects candidates with pgvector cosine distance (HNSW); SQLite scores in
  Python (fine for a small business knowledge base).
* Keyword overlap only counts Latin-script tokens and gets less weight when the query is in
  Telugu/Devanagari script, so English documents are not unfairly preferred.
* If the embedding provider fails at query time, retrieval falls back to keyword-only scoring
  (recorded in metrics and logs) instead of failing the customer's reply.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import Float, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import metrics
from app.core.constants import VERIFIED_STATUSES, VerificationStatus
from app.core.exceptions import ProviderError
from app.core.logging import get_logger
from app.models import KnowledgeChunk, KnowledgeDocument
from app.repositories.knowledge import KnowledgeRepository
from app.services.knowledge.embeddings import EmbeddingProvider, cosine, tokenize
from app.utils.language import detect_language

logger = get_logger(__name__)

VERIFICATION_WEIGHT = {
    VerificationStatus.VERIFIED_OFFICIAL.value: 1.15,
    VerificationStatus.VERIFIED_BY_OWNER.value: 1.15,
    VerificationStatus.THIRD_PARTY_REPORTED.value: 0.9,
    VerificationStatus.UNCONFIRMED.value: 0.85,
}
_STOP = {"the", "a", "an", "is", "are", "and", "or", "to", "of", "for", "in", "on", "do", "you", "i", "me",
         "my", "what", "how", "can", "please", "hi", "hello", "it", "this", "that", "with", "about", "your",
         "ki", "ka", "ke", "hai", "lo", "aa", "ga", "ni", "mee", "meeru", "aap", "kya", "enti"}
_NON_LATIN = re.compile(r"[ऀ-ॿఀ-౿]")
_LATIN_TOKEN = re.compile(r"^[a-z0-9]+$")
_LAST_IGNORED: dict[str, int] = {}
SAME_LANGUAGE_BOOST = 1.08  # prefer documents written in the customer's language


@dataclass(slots=True)
class RetrievedKnowledge:
    document_id: str
    title: str
    category: str
    content: str
    score: float
    verification_status: str
    source: str | None

    @property
    def verified(self) -> bool:
        return self.verification_status in {s.value for s in VERIFIED_STATUSES}


def _weights(query: str, have_vector: bool) -> tuple[float, float]:
    """(vector weight, keyword weight)."""
    if not have_vector:
        return 0.0, 1.0
    if _NON_LATIN.search(query):
        return 0.9, 0.1  # English keywords say little about a Telugu/Hindi-script question
    return 0.75, 0.25


class RetrievalService:
    def __init__(self, session: AsyncSession, embedder: EmbeddingProvider) -> None:
        self.session = session
        self.embedder = embedder
        self.repo = KnowledgeRepository(session)
        self.last_mode = "vector"
        self.ignored_chunks = 0

    async def _query_vector(self, query: str) -> list[float] | None:
        try:
            return await self.embedder.embed_query(query)
        except ProviderError as exc:
            metrics.inc("retrieval_fallback", {"reason": exc.code or "provider_error"})
            logger.warning("retrieval_keyword_fallback", extra={"reason": exc.code, "embedder": self.embedder.name})
            return None

    async def _count_ignored(self) -> int:
        count = await self.session.scalar(
            select(func.count()).select_from(KnowledgeChunk).where(
                (KnowledgeChunk.embedding_model != self.embedder.name) | KnowledgeChunk.embedding_model.is_(None)))
        return int(count or 0)

    async def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        min_score: float = 0.0,
        verified_only: bool = False,
        categories: list[str] | None = None,
    ) -> list[RetrievedKnowledge]:
        if not query.strip():
            return []
        qvec = await self._query_vector(query)
        self.last_mode = "vector" if qvec is not None else "keyword_fallback"
        statuses = [s.value for s in VERIFIED_STATUSES] if verified_only else list(VERIFICATION_WEIGHT)
        stmt = self.repo.active_chunks_query(statuses)
        if categories:
            stmt = stmt.where(KnowledgeDocument.category.in_(categories))
        if qvec is not None:
            # Never compare vectors from a different model/dimension.
            stmt = stmt.where(KnowledgeChunk.embedding_model == self.embedder.name,
                              KnowledgeChunk.embedding.is_not(None))
            dialect = self.session.bind.dialect.name if self.session.bind else "sqlite"
            if dialect == "postgresql":
                distance = KnowledgeChunk.embedding.op("<=>", return_type=Float)(qvec)
                stmt = stmt.order_by(distance).limit(max(top_k * 8, 40))
        rows = (await self.session.execute(stmt)).all()

        self.ignored_chunks = await self._count_ignored()
        if self.ignored_chunks:
            metrics.inc("retrieval_ignored_chunks", value=self.ignored_chunks)
        if self.ignored_chunks != _LAST_IGNORED.get(self.embedder.name):  # log on change, not every query
            _LAST_IGNORED[self.embedder.name] = self.ignored_chunks
            if self.ignored_chunks:
                logger.warning("retrieval_ignored_stale_chunks_run_reembed",
                               extra={"count": self.ignored_chunks, "embedder": self.embedder.name})

        w_vec, w_kw = _weights(query, qvec is not None)
        query_lang = detect_language(query, previous="en")
        query_lang = "te-Latn" if query_lang == "te-en" else query_lang
        q_terms = {t for t in tokenize(query) if t not in _STOP and len(t) > 1 and _LATIN_TOKEN.match(t)}
        q_terms_all = {t for t in tokenize(query) if t not in _STOP and len(t) > 1}
        scored: list[RetrievedKnowledge] = []
        for chunk, doc in rows:
            c_terms = set(tokenize(chunk.content))
            if qvec is not None:
                if chunk.embedding is None or len(chunk.embedding) != len(qvec):
                    continue
                vector_score = cosine(qvec, chunk.embedding)
                keyword = len(q_terms & c_terms) / len(q_terms) if q_terms else 0.0
            else:
                vector_score = 0.0
                keyword = len(q_terms_all & c_terms) / len(q_terms_all) if q_terms_all else 0.0
            score = (w_vec * vector_score + w_kw * keyword) * VERIFICATION_WEIGHT.get(doc.verification_status, 0.8)
            if (doc.language or "en") == query_lang:
                score *= SAME_LANGUAGE_BOOST
            if score >= min_score:
                scored.append(RetrievedKnowledge(
                    document_id=str(doc.id), title=doc.title, category=doc.category, content=chunk.content,
                    score=round(score, 4), verification_status=doc.verification_status, source=doc.source,
                ))
        scored.sort(key=lambda r: r.score, reverse=True)
        # Keep at most two chunks per document for diversity.
        results: list[RetrievedKnowledge] = []
        per_doc: dict[str, int] = {}
        for item in scored:
            if per_doc.get(item.document_id, 0) >= 2:
                continue
            per_doc[item.document_id] = per_doc.get(item.document_id, 0) + 1
            results.append(item)
            if len(results) >= top_k:
                break
        metrics.inc("retrievals", {"hit": str(bool(results)).lower(), "mode": self.last_mode})
        if results:
            metrics.observe_ms("retrieval_top_score_x1000", results[0].score * 1000)
        return results
