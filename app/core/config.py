"""Application configuration loaded from environment variables / .env.

Development and test environments run without any live credentials (mock providers are
used). Production validates that every critical setting is present and fails fast.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_DEV_SECRET = "development-only-change-me"


class Settings(BaseSettings):
    # Keys live only in environment variables / env files. `.env` is loaded first, then an optional
    # environment-specific file (`.env.development`, `.env.production`, ...) chosen by APP_ENV, so
    # development and production use separate provider keys. Real environment variables win over both.
    model_config = SettingsConfigDict(
        env_file=(".env", f".env.{os.getenv('APP_ENV', 'development')}"), extra="ignore", case_sensitive=False
    )

    # --- Application -------------------------------------------------------------------
    app_name: str = "H2H WhatsApp AI Backend"
    app_env: Literal["development", "test", "production"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    secret_key: str = _DEV_SECRET
    jwt_secret_key: str = _DEV_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:5173"])
    max_request_body_bytes: int = 1_048_576
    rate_limit_per_minute: int = 120
    login_rate_limit_per_minute: int = 10
    metrics_token: str | None = None
    auto_create_tables: bool = False
    # Seed H2H business, branches, services and knowledge on startup (idempotent; never overwrites
    # existing rows). Needed for throwaway databases such as SQLite in /tmp on Render.
    auto_seed: bool = True
    # ALWAYS_REPLY (owner request 2026-12-06): the AI answers every customer message. No human
    # takeover pause, no auto-escalation/suppression, and validator issues are logged but never
    # replace the AI's reply with a canned message. Set ALWAYS_REPLY=false for the strict mode.
    always_reply: bool = True

    # --- Data stores -------------------------------------------------------------------
    database_url: str = "sqlite+aiosqlite:///./h2h_dev.db"
    database_pool_size: int = 5
    redis_url: str | None = None
    queue_backend: Literal["inline", "redis"] = "inline"

    # --- Conversational LLM ----------------------------------------------------------------
    # nvidia = NVIDIA NIM (OpenAI-compatible), groq = Groq Cloud, mock = offline deterministic.
    llm_provider: Literal["nvidia", "groq", "mock"] = "nvidia"
    # Max simultaneous LLM calls per process; extra messages wait instead of hitting 429s.
    llm_max_concurrency: int = 4
    # Max seconds a request may wait for a concurrency slot before failing over (queue_timeout).
    llm_queue_timeout_seconds: float = 30
    # Retry budgets per failure class (5xx uses NVIDIA_/GROQ_MAX_RETRIES).
    llm_rate_limit_retries: int = 2
    llm_timeout_retries: int = 1
    # Cap on total backoff sleep per request, so a WhatsApp customer never waits minutes.
    llm_max_retry_wait_seconds: float = 20

    # NVIDIA NIM. Default (owner's choice): Mistral Large 4 with NVIDIA_REASONING_EFFORT=low.
    # Alternative: minimaxai/minimax-m3.1-flash with NVIDIA_REASONING_EFFORT= (empty).
    nvidia_api_key: str | None = None
    nvidia_model: str | None = "mistralai/mistral-large-4-1t-a52b"
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_temperature: float = 0.3
    # Mistral Large 4 is a reasoning model: reasoning tokens count against max_tokens, so keep
    # REASONING_EFFORT low (fast, ~20s) and leave headroom for the visible answer.
    nvidia_max_tokens: int = 1500
    # Only sent when non-empty. "low" for Mistral Large 4 (reasoning model); empty for MiniMax.
    nvidia_reasoning_effort: Literal["low", "medium", "high", ""] = "low"
    # WhatsApp users should not wait minutes: worst case before the safe fallback is
    # timeout x (retries + 1). 45 s x 2 = 90 s.
    nvidia_timeout_seconds: float = 45
    nvidia_max_retries: int = 1

    # Groq Cloud
    groq_api_key: str | None = None
    groq_model: str | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_temperature: float = 0.3
    groq_max_tokens: int = 800
    groq_timeout_seconds: float = 30
    groq_max_retries: int = 3
    # Only sent when non-empty. Use "low" for reasoning models such as openai/gpt-oss-120b
    # (fast replies); leave empty for non-reasoning models.
    groq_reasoning_effort: Literal["low", "medium", "high", ""] = ""

    # --- Jev / TypeSafe (structured decisions) -----------------------------------------
    typesafe_api_key: str | None = None
    jev_model: str = "jev-latest"
    jev_base_url: str = "https://api.typesafe.ai"
    jev_timeout_seconds: float = 10
    jev_enabled: bool = False  # off by default (owner request 2026-12-06): intent via local rules
    jev_max_retries: int = 2
    jev_max_concurrency: int = 8
    jev_queue_timeout_seconds: float = 5
    jev_max_retry_wait_seconds: float = 3

    # --- Embeddings ----------------------------------------------------------------------
    # Vector size is fixed at 1024 by migration 0002 (app.database.base.EMBEDDING_DIM).
    # hash = local/offline (tests, CI); nvidia = multilingual NVIDIA NIM embeddings (production).
    embedding_provider: Literal["hash", "openai_compatible", "nvidia"] = "hash"
    embedding_base_url: str | None = None  # nvidia: defaults to NVIDIA_BASE_URL
    embedding_api_key: str | None = None  # nvidia: defaults to NVIDIA_API_KEY
    embedding_model: str | None = None  # nvidia: defaults to nvidia/nemotron-3.5-embed-1b
    embedding_dimensions: int = 1024  # must equal EMBEDDING_DIM (Matryoshka truncation)
    embedding_timeout_seconds: float = 30
    embedding_max_retries: int = 3
    embedding_batch_size: int = 32
    retrieval_top_k: int = 5
    retrieval_min_score: float = 0.15

    # --- Meta WhatsApp Cloud API ---------------------------------------------------------
    meta_app_id: str | None = None
    meta_app_secret: str | None = None
    meta_verify_token: str | None = None
    meta_access_token: str | None = None
    meta_phone_number_id: str | None = None
    meta_waba_id: str | None = None
    meta_api_version: str = "v22.0"
    meta_graph_base_url: str = "https://graph.facebook.com"
    meta_timeout_seconds: float = 15
    meta_max_retries: int = 3
    whatsapp_mock_mode: bool | None = None  # None => auto (mock when credentials missing)
    mark_inbound_as_read: bool = True

    # --- Behaviour / policy --------------------------------------------------------------
    ai_auto_reply_enabled: bool = True
    intent_confidence_threshold: float = 0.40
    escalation_probability_threshold: float = 0.6
    safety_block_threshold: float = 0.7
    takeover_on_business_app_reply: bool = False
    human_takeover_auto_release_minutes: int = 0  # 0 = never auto-release
    reopen_closed_conversations: bool = True
    history_message_limit: int = 12
    service_window_hours: int = 24
    campaigns_enabled: bool = False
    campaign_send_interval_seconds: float = 1.0
    webhook_max_retries: int = 5
    worker_poll_interval_seconds: float = 5.0
    worker_stale_event_seconds: int = 30
    prompt_file: str = "app/prompts/h2h_system.md"

    # --- Staff notifications -------------------------------------------------------------
    # Optional outbound webhook (e.g. n8n) called for every staff notification. Signed with
    # X-H2H-Signature: sha256=<hmac of body with NOTIFY_WEBHOOK_SECRET>.
    notify_webhook_url: str | None = None
    notify_webhook_secret: str | None = None
    notify_webhook_timeout_seconds: float = 5
    # Privacy: external notifications carry metadata only. Set true ONLY if staff tooling truly needs a
    # (PII-masked) message preview.
    notify_webhook_include_preview: bool = False

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("debug", "jev_enabled", "ai_auto_reply_enabled", mode="before")
    @classmethod
    def _parse_bool(cls, value: object) -> object:
        # Some hosts set DEBUG=release; only explicit truthy strings enable a flag.
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return value

    @field_validator("groq_model", "nvidia_model", "redis_url", "meta_api_version", mode="before")
    @classmethod
    def _blank_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    # --- Derived properties ----------------------------------------------------------------
    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def groq_configured(self) -> bool:
        return bool(self.groq_api_key and self.groq_model)

    @property
    def nvidia_configured(self) -> bool:
        return bool(self.nvidia_api_key and self.nvidia_model)

    @property
    def llm_configured(self) -> bool:
        return {"nvidia": self.nvidia_configured, "groq": self.groq_configured}.get(self.llm_provider, False)

    @property
    def jev_configured(self) -> bool:
        return bool(self.jev_enabled and self.typesafe_api_key)

    @property
    def meta_send_configured(self) -> bool:
        return bool(self.meta_access_token and self.meta_phone_number_id)

    @property
    def use_whatsapp_mock(self) -> bool:
        if self.whatsapp_mock_mode is not None:
            return self.whatsapp_mock_mode
        return not self.meta_send_configured

    @property
    def use_llm_mock(self) -> bool:
        return self.llm_provider == "mock" or not self.llm_configured

    def validate_runtime(self) -> None:
        """Fail fast when production is missing critical configuration."""
        if not self.is_production:
            return
        problems: list[str] = []
        if self.secret_key == _DEV_SECRET or len(self.secret_key) < 32:
            problems.append("SECRET_KEY (>=32 random chars)")
        if self.jwt_secret_key == _DEV_SECRET or len(self.jwt_secret_key) < 32:
            problems.append("JWT_SECRET_KEY (>=32 random chars)")
        if self.is_sqlite:
            problems.append("DATABASE_URL (PostgreSQL required in production)")
        for name in ("meta_app_secret", "meta_verify_token", "meta_access_token",
                     "meta_phone_number_id", "meta_api_version"):
            if not getattr(self, name):
                problems.append(name.upper())
        if self.whatsapp_mock_mode:
            problems.append("WHATSAPP_MOCK_MODE must not be true in production")
        if self.llm_provider == "mock":
            problems.append("LLM_PROVIDER=mock is not allowed in production")
        elif self.llm_provider == "groq" and not self.groq_configured:
            problems.append("GROQ_API_KEY and GROQ_MODEL")
        elif self.llm_provider == "nvidia" and not self.nvidia_configured:
            problems.append("NVIDIA_API_KEY and NVIDIA_MODEL")
        if self.jev_enabled and not self.typesafe_api_key:
            problems.append("TYPESAFE_API_KEY (or set JEV_ENABLED=false)")
        if self.queue_backend == "redis" and not self.redis_url:
            problems.append("REDIS_URL (QUEUE_BACKEND=redis)")
        if self.debug:
            problems.append("DEBUG must be false in production")
        if problems:
            raise RuntimeError("Invalid production configuration: " + ", ".join(problems))


@lru_cache
def get_settings() -> Settings:
    return Settings()
