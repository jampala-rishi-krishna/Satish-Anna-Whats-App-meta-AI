"""Dependency container: builds providers once per process (API or worker)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.services.ai.decision_engine import DecisionEngine
from app.services.ai.groq_client import LLMProvider, build_llm_provider
from app.services.ai.jev_client import JevClient
from app.services.ai.orchestrator import AIOrchestrator
from app.services.knowledge.embeddings import EmbeddingProvider, build_embedder
from app.services.whatsapp.client import WhatsAppClient, build_whatsapp_client


@dataclass
class ServiceContainer:
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    llm: LLMProvider
    jev: JevClient
    whatsapp: WhatsAppClient
    embedder: EmbeddingProvider
    redis: Any | None = None

    @classmethod
    def build(cls, settings: Settings, session_factory: async_sessionmaker[AsyncSession],
              redis: Any | None = None) -> ServiceContainer:
        return cls(
            settings=settings,
            session_factory=session_factory,
            llm=build_llm_provider(settings),
            jev=JevClient(settings),
            whatsapp=build_whatsapp_client(settings),
            embedder=build_embedder(settings),
            redis=redis,
        )

    def orchestrator(self, session: AsyncSession) -> AIOrchestrator:
        return AIOrchestrator(
            session, self.settings, llm=self.llm, decision_engine=DecisionEngine(self.jev),
            whatsapp=self.whatsapp, embedder=self.embedder,
        )

    async def aclose(self) -> None:
        for client in (self.llm, self.jev, self.whatsapp):
            http = getattr(client, "_client", None)
            if http is not None and hasattr(http, "aclose"):
                await http.aclose()
        if self.redis is not None:
            try:
                await self.redis.aclose()
            except Exception:  # noqa: S110 - best effort on shutdown
                pass
