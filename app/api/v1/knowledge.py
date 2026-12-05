"""Knowledge base management and ingestion (admin)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import AdminDep, ContainerDep, SessionDep, StaffDep
from app.models import KnowledgeDocument
from app.repositories.knowledge import KnowledgeRepository
from app.schemas.business import (
    KnowledgeDocumentCreate,
    KnowledgeDocumentRead,
    KnowledgeIngestRequest,
    KnowledgeIngestResponse,
    KnowledgeSearchRequest,
    RetrievedChunk,
)
from app.services.audit import record_audit
from app.services.knowledge.ingestion import KnowledgeIngestionService
from app.services.knowledge.retrieval import RetrievalService
from app.utils.pagination import Page, PageParams, page_params, paginate

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
PageDep = Annotated[PageParams, Depends(page_params)]


@router.get("", response_model=Page[KnowledgeDocumentRead])
async def list_knowledge(session: SessionDep, _: StaffDep, params: PageDep,
                         category: str | None = Query(None, max_length=80),
                         active: bool | None = None) -> dict[str, Any]:
    items, total = await paginate(session, KnowledgeRepository(session).list_query(category=category, active=active),
                                  params)
    return {"items": items, "total": total, "page": params.page, "page_size": params.page_size}


@router.post("", response_model=KnowledgeDocumentRead, status_code=status.HTTP_201_CREATED,
             summary="Create or update (by title) a knowledge document")
async def create_knowledge(body: KnowledgeDocumentCreate, session: SessionDep, user: AdminDep,
                           container: ContainerDep) -> KnowledgeDocument:
    doc, chunks = await KnowledgeIngestionService(session, container.embedder).upsert_document(
        title=body.title, content=body.content, category=body.category, source=body.source,
        verification_status=body.verification_status.value, ingest=body.ingest,
    )
    record_audit(session, actor_id=user.id, action="knowledge.upsert", entity_type="knowledge_document",
                 entity_id=doc.id, details={"chunks": chunks, "verification_status": body.verification_status.value})
    await session.commit()
    return doc


@router.post("/ingest", response_model=KnowledgeIngestResponse, summary="Re-chunk and re-embed documents")
async def ingest(session: SessionDep, user: AdminDep, container: ContainerDep,
                 body: KnowledgeIngestRequest | None = None) -> KnowledgeIngestResponse:
    ids = body.document_ids if body else None
    docs, chunks = await KnowledgeIngestionService(session, container.embedder).ingest(ids)
    record_audit(session, actor_id=user.id, action="knowledge.ingest", entity_type="knowledge",
                 details={"documents": docs, "chunks": chunks})
    await session.commit()
    return KnowledgeIngestResponse(documents=docs, chunks=chunks, embedding_provider=container.embedder.name)


@router.post("/search", response_model=list[RetrievedChunk], summary="Test retrieval (staff)")
async def search(body: KnowledgeSearchRequest, session: SessionDep, _: StaffDep,
                 container: ContainerDep) -> list[RetrievedChunk]:
    results = await RetrievalService(session, container.embedder).search(
        body.query, top_k=body.top_k, verified_only=body.verified_only)
    return [RetrievedChunk(document_id=r.document_id, title=r.title, category=r.category,  # type: ignore[arg-type]
                           content=r.content, score=r.score, verification_status=r.verification_status,
                           source=r.source) for r in results]
