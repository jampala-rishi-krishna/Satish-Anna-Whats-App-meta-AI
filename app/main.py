"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import build_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import BodySizeLimitMiddleware, RateLimiter, RateLimitMiddleware, RequestContextMiddleware
from app.database.init_db import create_all, seed_business, seed_knowledge
from app.database.session import dispose_engine, get_engine, get_session_factory
from app.services.container import ServiceContainer
from app.workers.queue import InlineQueue, RedisQueue, connect_redis
from app.workers.webhook_worker import WebhookProcessor

logger = get_logger(__name__)


async def _seed(container: ServiceContainer) -> None:
    """Load H2H business facts and knowledge so the assistant never answers from an empty database."""
    try:
        async with get_session_factory()() as session:
            await seed_business(session)
            await seed_knowledge(session, container.embedder)
    except Exception as exc:  # never block startup on seeding
        logger.warning("startup_seed_failed", extra={"exc_type": type(exc).__name__, "error": str(exc)[:300]})


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.validate_runtime()  # production fails fast on missing critical config
    if settings.auto_create_tables:
        await create_all(get_engine())
    redis = await connect_redis(settings.redis_url)
    container = ServiceContainer.build(settings, get_session_factory(), redis)
    if settings.auto_seed:
        await _seed(container)
    processor = WebhookProcessor(container)
    if settings.queue_backend == "redis" and redis is not None:
        app.state.queue = RedisQueue(redis)
    else:
        if settings.queue_backend == "redis":
            logger.warning("redis_queue_unavailable_falling_back_to_inline")
        app.state.queue = InlineQueue(processor.process)
    app.state.container, app.state.processor, app.state.redis = container, processor, redis
    app.state.rate_limiter.redis = redis
    logger.info("startup", extra={
        "env": settings.app_env, "llm": container.llm.name, "llm_model": container.llm.model,
        "jev_enabled": container.jev.enabled, "whatsapp_mock": container.whatsapp.is_mock,
        "queue": app.state.queue.name,
    })
    try:
        yield
    finally:
        await app.state.queue.drain()  # graceful: finish in-flight inline jobs
        await container.aclose()
        await dispose_engine()
        logger.info("shutdown")


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    docs = not settings.is_production
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Hair 2 Hair Studio WhatsApp AI backend. Meta webhook: GET/POST /webhooks/whatsapp",
        # Never let Starlette render tracebacks (they can contain request data) - even in development.
        debug=False,
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    limiter = RateLimiter()
    app.state.rate_limiter = limiter
    register_exception_handlers(app)
    app.include_router(build_router())
    # Middleware order: last added runs first.
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
                       allow_headers=["Authorization", "Content-Type", "X-Request-ID"])
    app.add_middleware(RateLimitMiddleware, limiter=limiter, per_minute=settings.rate_limit_per_minute,
                       login_per_minute=settings.login_rate_limit_per_minute)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_body_bytes)
    app.add_middleware(RequestContextMiddleware, hsts=settings.is_production)
    return app


app = create_app()
