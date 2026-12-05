"""Replaceable embedding providers.

All providers implement `EmbeddingProvider`:
    name             unique id stored on every chunk (`embedding_model`); chunks embedded by a
                     different provider/model are never compared with this provider's vectors
    dim              vector size; must equal EMBEDDING_DIM (the DB column size)
    embed_documents  vectors for knowledge passages (asymmetric models: input_type=passage)
    embed_query      vector for a customer question (asymmetric models: input_type=query)

Providers:
* nvidia             NVIDIA NIM `/embeddings` (default model nvidia/nemotron-3.5-embed-1b).
                     Multilingual (Telugu, Hindi, English, romanised text), asymmetric
                     query/passage embeddings, Matryoshka `dimensions` truncation to 1024.
                     Verified live 2026-12-02.
* openai_compatible  any OpenAI-style `/embeddings` endpoint returning EMBEDDING_DIM vectors.
* hash               local deterministic feature hashing (offline: tests, CI, no key). Lexical
                     only: it does not match Telugu/Hindi questions to English documents.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import time
from typing import Any, Protocol

import httpx

from app.core import metrics
from app.core.config import Settings
from app.core.exceptions import ProviderError
from app.core.logging import get_logger
from app.database.base import EMBEDDING_DIM
from app.utils.retry import backoff_delay, rate_limit_wait

logger = get_logger(__name__)
_TOKEN = re.compile(r"[\wऀ-ॿఀ-౿]+", re.UNICODE)
DEFAULT_NVIDIA_EMBEDDING_MODEL = "nvidia/nemotron-3.5-embed-1b"


class EmbeddingProvider(Protocol):
    name: str
    dim: int

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    async def embed_query(self, text: str) -> list[float]: ...
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text or "")]


def _bucket(feature: str, dim: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
    value = int.from_bytes(digest, "little")
    return value % dim, (1.0 if (value >> 63) & 1 else -1.0)


class HashEmbedder:
    """Offline lexical embedder. Its name includes the dim so a dim change never mixes vectors."""

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        self.dim = dim
        self.name = f"hash-v1-{dim}"

    def embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = tokenize(text)
        features: list[tuple[str, float]] = [(f"w:{t}", 1.0) for t in tokens]
        features += [(f"b:{a}_{b}", 0.7) for a, b in zip(tokens, tokens[1:], strict=False)]
        for t in tokens:
            padded = f"#{t}#"
            features += [(f"c:{padded[i:i + 3]}", 0.35) for i in range(max(len(padded) - 2, 0))]
        for feature, weight in features:
            idx, sign = _bucket(feature, self.dim)
            vec[idx] += sign * weight
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_one(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self.embed_one(text)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await self.embed_documents(texts)


class _HttpEmbedder:
    """Shared HTTP logic: batching, bounded retries honouring Retry-After, dim validation."""

    provider = "embeddings"

    def __init__(self, *, base_url: str, api_key: str | None, model: str, dim: int, timeout: float,
                 max_retries: int, batch_size: int, http_client: httpx.AsyncClient | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.dim = dim
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.batch_size = max(1, batch_size)
        self._client = http_client

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout)
        return self._client

    def _body(self, texts: list[str], input_type: str) -> dict[str, Any]:  # pragma: no cover - overridden
        return {"model": self.model, "input": texts}

    async def _post(self, texts: list[str], input_type: str) -> list[list[float]]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        body = self._body(texts, input_type)
        for attempt in range(self.max_retries + 1):
            start = time.perf_counter()
            try:
                response = await self._http().post(f"{self.base_url}/embeddings", json=body, headers=headers)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                metrics.inc("embedding_requests", {"outcome": "network_error"})
                if attempt >= self.max_retries:
                    raise ProviderError(self.provider, f"network error: {type(exc).__name__}", retryable=True,
                                        code="network_error") from exc
                await asyncio.sleep(backoff_delay(attempt))
                continue
            metrics.observe_ms("embedding_latency", (time.perf_counter() - start) * 1000)
            if response.status_code == 429 or response.status_code >= 500:
                code = "rate_limited" if response.status_code == 429 else "provider_unavailable"
                metrics.inc("embedding_requests", {"outcome": code})
                if attempt >= self.max_retries:
                    raise ProviderError(self.provider, code, retryable=True, code=code,
                                        status_code=response.status_code)
                wait = rate_limit_wait(response.headers)
                await asyncio.sleep(backoff_delay(attempt, retry_after=wait))
                continue
            if not response.is_success:
                metrics.inc("embedding_requests", {"outcome": f"http_{response.status_code}"})
                raise ProviderError(self.provider, f"http_{response.status_code}", code=f"http_{response.status_code}",
                                    status_code=response.status_code)
            try:
                items = sorted(response.json()["data"], key=lambda d: d.get("index", 0))
                vectors = [[float(x) for x in item["embedding"]] for item in items]
            except (ValueError, KeyError, TypeError) as exc:
                raise ProviderError(self.provider, "invalid response", code="invalid_response") from exc
            if len(vectors) != len(texts):
                raise ProviderError(self.provider, "vector count mismatch", code="invalid_response")
            if any(len(v) != self.dim for v in vectors):
                raise ProviderError(self.provider, f"expected {self.dim}-dim vectors", code="dimension_mismatch")
            metrics.inc("embedding_requests", {"outcome": "ok"})
            return vectors
        raise ProviderError(self.provider, "retries exhausted", retryable=True)  # pragma: no cover

    async def _embed(self, texts: list[str], input_type: str) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            out.extend(await self._post(texts[i:i + self.batch_size], input_type))
        return out

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return await self._embed(texts, "passage") if texts else []

    async def embed_query(self, text: str) -> list[float]:
        [vector] = await self._embed([text], "query")
        return vector

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await self.embed_documents(texts)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()


class NvidiaEmbedder(_HttpEmbedder):
    """NVIDIA NIM embeddings (asymmetric query/passage, Matryoshka `dimensions`)."""

    provider = "nvidia_embeddings"

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        api_key = settings.embedding_api_key or settings.nvidia_api_key
        if not api_key:
            raise RuntimeError("EMBEDDING_API_KEY or NVIDIA_API_KEY is required for EMBEDDING_PROVIDER=nvidia")
        model = settings.embedding_model or DEFAULT_NVIDIA_EMBEDDING_MODEL
        super().__init__(
            base_url=settings.embedding_base_url or settings.nvidia_base_url, api_key=api_key, model=model,
            dim=settings.embedding_dimensions, timeout=settings.embedding_timeout_seconds,
            max_retries=settings.embedding_max_retries, batch_size=settings.embedding_batch_size,
            http_client=http_client,
        )
        self.name = f"nvidia:{model}:{self.dim}"

    def _body(self, texts: list[str], input_type: str) -> dict[str, Any]:
        return {"model": self.model, "input": texts, "input_type": input_type, "encoding_format": "float",
                "dimensions": self.dim, "truncate": "END"}


class OpenAICompatibleEmbedder(_HttpEmbedder):
    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        if not (settings.embedding_base_url and settings.embedding_model):
            raise RuntimeError("EMBEDDING_BASE_URL and EMBEDDING_MODEL are required")
        super().__init__(
            base_url=settings.embedding_base_url, api_key=settings.embedding_api_key,
            model=settings.embedding_model, dim=settings.embedding_dimensions,
            timeout=settings.embedding_timeout_seconds, max_retries=settings.embedding_max_retries,
            batch_size=settings.embedding_batch_size, http_client=http_client,
        )
        self.name = f"oai:{settings.embedding_model}:{self.dim}"

    def _body(self, texts: list[str], input_type: str) -> dict[str, Any]:
        return {"model": self.model, "input": texts}


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def build_embedder(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_dimensions != EMBEDDING_DIM:
        raise RuntimeError(
            f"EMBEDDING_DIMENSIONS={settings.embedding_dimensions} does not match the database column "
            f"({EMBEDDING_DIM}); add a migration before changing it"
        )
    if settings.embedding_provider == "nvidia":
        return NvidiaEmbedder(settings)
    if settings.embedding_provider == "openai_compatible":
        return OpenAICompatibleEmbedder(settings)
    return HashEmbedder()
