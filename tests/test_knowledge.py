import json
import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.core.exceptions import ProviderError
from app.database.base import EMBEDDING_DIM
from app.database.init_db import seed_knowledge
from app.database.seed_data import knowledge_documents, multilingual_documents
from app.models import Base, KnowledgeChunk, KnowledgeDocument
from app.services.knowledge.chunking import chunk_text
from app.services.knowledge.embeddings import HashEmbedder, NvidiaEmbedder, build_embedder, cosine
from app.services.knowledge.ingestion import KnowledgeIngestionService
from app.services.knowledge.retrieval import RetrievalService


def test_chunking_respects_size_and_sections():
    text = "# A\n\n" + ("Sentence about wigs. " * 80) + "\n\n# B\n\nShort section about bonding."
    chunks = chunk_text(text, max_chars=400, overlap_chars=50)
    assert len(chunks) >= 3
    assert all(len(c) <= 500 for c in chunks)
    assert chunks[-1].startswith("# B")
    assert chunk_text("") == []


async def test_hash_embedder_similarity():
    emb = HashEmbedder()
    a, b, c = await emb.embed(["hair patch for men", "men hair patches", "Dilsukhnagar branch address"])
    assert len(a) == EMBEDDING_DIM == 1024
    assert cosine(a, b) > cosine(a, c)


def test_seed_knowledge_excludes_unverified_facts():
    text = " ".join(d["content"] for d in knowledge_documents())
    digits = text.replace(" ", "")
    assert "08511096217" not in digits and "08460300112" not in digits  # unverified directory numbers
    assert "10:00 PM" not in text  # conflicting directory hours
    assert "₹" not in text and "Rs." not in text


def test_search_returns_relevant_document(client, staff_headers):
    r = client.post("/api/v1/knowledge/search", json={"query": "chemotherapy wig", "top_k": 3},
                    headers=staff_headers)
    assert r.status_code == 200
    titles = [i["title"] for i in r.json()]
    # Topic-level: the English doc or one of its translations (same verified facts) must lead.
    assert all(t.startswith("Service: Chemotherapy Wigs") for t in titles[:2])


def test_search_verified_only(client, staff_headers):
    r = client.post("/api/v1/knowledge/search", json={"query": "Dilsukhnagar branch", "verified_only": True},
                    headers=staff_headers)
    assert all(i["verification_status"].startswith("VERIFIED") for i in r.json())


def test_list_knowledge(client, staff_headers):
    r = client.get("/api/v1/knowledge", params={"category": "pricing"}, headers=staff_headers)
    assert r.status_code == 200 and r.json()["items"][0]["title"] == "Pricing policy"


def test_create_and_ingest_admin_only(client, staff_headers, admin_headers):
    doc = {"title": "Test FAQ document", "content": "Customers can ask the team about patch colours.",
           "category": "faq", "verification_status": "VERIFIED_BY_OWNER"}
    assert client.post("/api/v1/knowledge", json=doc, headers=staff_headers).status_code == 403
    assert client.post("/api/v1/knowledge/ingest", headers=staff_headers).status_code == 403
    assert client.post("/api/v1/knowledge/ingest").status_code == 401
    r = client.post("/api/v1/knowledge", json=doc, headers=admin_headers)
    assert r.status_code == 201, r.text
    r = client.post("/api/v1/knowledge/ingest", json={"document_ids": [r.json()["id"]]}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["documents"] == 1 and r.json()["chunks"] >= 1
    r = client.post("/api/v1/knowledge/search", json={"query": "patch colours"}, headers=staff_headers)
    assert r.json()[0]["title"] == "Test FAQ document"


def test_business_endpoints(client, staff_headers):
    business = client.get("/api/v1/business", headers=staff_headers).json()
    assert business["business_name"] == "Hair 2 Hair Studio"
    branches = {b["branch_name"]: b for b in client.get("/api/v1/branches", headers=staff_headers).json()}
    assert branches["Khammam"]["hours_verification_status"] == "VERIFIED_OFFICIAL"
    dsnr = branches["Dilsukhnagar, Hyderabad"]
    assert dsnr["phone_number"] == "+91 81219 99243" and dsnr["phone_verification_status"] == "VERIFIED_BY_OWNER"
    assert dsnr["opening_hours"] is None
    services = client.get("/api/v1/services", headers=staff_headers).json()
    assert len(services) == 16 and all(s["price_min"] is None and not s["pricing_verified"] for s in services)


# --- Phase 2: multilingual embeddings -------------------------------------------------------
def _nvidia_settings(**overrides) -> Settings:
    base = {"embedding_provider": "nvidia", "embedding_model": "nvidia/nemotron-3.5-embed-1b",
            "embedding_api_key": "test-key", "embedding_max_retries": 2, "embedding_batch_size": 2,
            "nvidia_base_url": "https://nim.test/v1"}
    return Settings(**{**base, **overrides})


def _vec(seed: int, dim: int = EMBEDDING_DIM) -> list[float]:
    return [((i * 31 + seed * 17) % 97) / 97.0 for i in range(dim)]


def _embedding_transport(calls: list[dict], *, fail_first: int = 0, dim: int = EMBEDDING_DIM) -> httpx.MockTransport:
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        body = json.loads(request.content)
        calls.append({"body": body, "auth": request.headers.get("authorization")})
        if state["n"] <= fail_first:
            return httpx.Response(429, headers={"retry-after": "0"}, json={"error": "rate limited"})
        data = [{"index": i, "embedding": _vec(len(t), dim)} for i, t in enumerate(body["input"])]
        return httpx.Response(200, json={"data": data})

    return httpx.MockTransport(handler)


async def test_nvidia_embedder_query_vs_passage_and_batching():
    calls: list[dict] = []
    emb = NvidiaEmbedder(_nvidia_settings(), http_client=httpx.AsyncClient(transport=_embedding_transport(calls)))
    docs = await emb.embed_documents(["a", "bb", "ccc"])
    q = await emb.embed_query("hair patch price entha?")
    assert len(docs) == 3 and all(len(v) == EMBEDDING_DIM for v in docs) and len(q) == EMBEDDING_DIM
    assert [c["body"]["input_type"] for c in calls] == ["passage", "passage", "query"]  # batch size 2
    assert all(c["body"]["dimensions"] == EMBEDDING_DIM and c["body"]["model"] == "nvidia/nemotron-3.5-embed-1b"
               for c in calls)
    assert calls[0]["auth"] == "Bearer test-key"
    assert emb.name == f"nvidia:nvidia/nemotron-3.5-embed-1b:{EMBEDDING_DIM}"


async def test_nvidia_embedder_retries_429_then_succeeds():
    calls: list[dict] = []
    emb = NvidiaEmbedder(_nvidia_settings(),
                         http_client=httpx.AsyncClient(transport=_embedding_transport(calls, fail_first=2)))
    assert len(await emb.embed_query("hi")) == EMBEDDING_DIM
    assert len(calls) == 3


async def test_nvidia_embedder_bounded_retries_raise():
    calls: list[dict] = []
    emb = NvidiaEmbedder(_nvidia_settings(),
                         http_client=httpx.AsyncClient(transport=_embedding_transport(calls, fail_first=99)))
    with pytest.raises(ProviderError) as err:
        await emb.embed_query("hi")
    assert err.value.code == "rate_limited" and len(calls) == 3  # 1 + embedding_max_retries


async def test_nvidia_embedder_rejects_wrong_dimension():
    emb = NvidiaEmbedder(_nvidia_settings(),
                         http_client=httpx.AsyncClient(transport=_embedding_transport([], dim=384)))
    with pytest.raises(ProviderError) as err:
        await emb.embed_query("hi")
    assert err.value.code == "dimension_mismatch"


def test_embedder_dimension_must_match_column():
    with pytest.raises(RuntimeError):
        build_embedder(Settings(embedding_provider="hash", embedding_dimensions=384))
    assert build_embedder(Settings(embedding_provider="hash")).dim == EMBEDDING_DIM


@pytest.fixture
async def kb_session():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


class _FailingEmbedder(HashEmbedder):
    async def embed_query(self, text: str) -> list[float]:
        raise ProviderError("nvidia_embeddings", "down", code="provider_unavailable")


async def test_retrieval_never_mixes_models_and_reembeds_stale(kb_session):
    await seed_knowledge(kb_session, HashEmbedder())
    doc = KnowledgeDocument(title="Old model doc", content="Chemotherapy wig special notes", category="faq",
                            verification_status="VERIFIED_BY_OWNER", language="en")
    kb_session.add(doc)
    await kb_session.flush()
    kb_session.add(KnowledgeChunk(id=uuid.uuid4(), document_id=doc.id, chunk_index=0,
                                  content="Chemotherapy wig special notes", embedding=_vec(1),
                                  embedding_model="nvidia:some-other-model:1024", chunk_metadata={}))
    await kb_session.commit()
    svc = RetrievalService(kb_session, HashEmbedder())
    results = await svc.search("chemotherapy wig special notes", top_k=10)
    assert "Old model doc" not in [r.title for r in results]
    assert svc.ignored_chunks == 1
    ingestion = KnowledgeIngestionService(kb_session, HashEmbedder())
    assert doc.id in await ingestion.stale_document_ids()
    await ingestion.reembed_stale()
    assert await ingestion.stale_document_ids() == []
    results = await RetrievalService(kb_session, HashEmbedder()).search("chemotherapy wig special notes", top_k=3)
    assert results[0].title == "Old model doc"


async def test_retrieval_falls_back_to_keywords_when_embedder_fails(kb_session):
    await seed_knowledge(kb_session, HashEmbedder())
    svc = RetrievalService(kb_session, _FailingEmbedder())
    results = await svc.search("wholesale hair products bulk", top_k=3)
    assert svc.last_mode == "keyword_fallback"
    assert results and any("Wholesale" in r.title for r in results)


async def test_multilingual_retrieval_with_translated_docs(kb_session):
    await seed_knowledge(kb_session, HashEmbedder())
    svc = RetrievalService(kb_session, HashEmbedder())
    titles = [r.title for r in await svc.search("హెయిర్ ప్యాచ్ ధర ఎంత?", top_k=3)]
    assert "Pricing policy (Telugu)" in titles


def test_multilingual_docs_cover_languages_and_topics():
    docs = multilingual_documents()
    assert {d["language"] for d in docs} == {"te", "te-Latn", "hi", "hi-Latn"}
    bases = {d["title"].rsplit(" (", 1)[0] for d in docs}
    assert {"About Hair 2 Hair Studio", "Free consultation", "Pricing policy", "Khammam branch",
            "Dilsukhnagar, Hyderabad branch", "Service: Chemotherapy Wigs", "Wholesale enquiries"} <= bases
    english = {d["title"]: d["verification_status"] for d in knowledge_documents() if not d.get("language")}
    for d in docs:  # translations keep the original's verification status
        assert d["verification_status"] == english[d["title"].rsplit(" (", 1)[0]]


def test_multilingual_docs_contain_no_unverified_facts():
    import re

    text = " ".join(d["content"] for d in multilingual_documents())
    assert not re.search(r"\d{5}\s?\d{5}", text)  # no phone numbers (only 6-digit PIN codes)
    assert not re.search(r"\d{1,2}(:\d{2})?\s?(AM|PM|am|pm)", text)  # no hours
    assert "₹" not in text and "Rs" not in text and "रुपये" not in text  # no prices
