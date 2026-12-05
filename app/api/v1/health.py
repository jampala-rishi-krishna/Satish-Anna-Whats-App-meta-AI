"""Health endpoints. Liveness never touches the DB or Redis; readiness checks the DB."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text

from app.api.deps import AdminDep, ContainerDep, SessionDep, SettingsDep
from app.core import metrics
from app.core.security import constant_time_equals

router = APIRouter(tags=["health"])


@router.get("/health", summary="Basic health")
async def health(settings: SettingsDep) -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name, "env": settings.app_env}


@router.get("/health/live", summary="Liveness probe")
async def live() -> dict[str, str]:
    return {"status": "alive"}


@router.get("/health/ready", summary="Readiness probe (database connectivity)")
async def ready(session: SessionDep, request: Request) -> JSONResponse:
    checks: dict[str, str] = {}
    try:
        await asyncio.wait_for(session.execute(text("SELECT 1")), timeout=3)
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error:{type(exc).__name__}"
    redis = getattr(request.app.state, "redis", None)
    if redis is not None:
        try:
            await asyncio.wait_for(redis.ping(), timeout=2)
            checks["redis"] = "ok"
        except Exception:
            checks["redis"] = "unavailable (degraded: DB sweep recovers jobs)"
    ok = checks["database"] == "ok"
    return JSONResponse(status_code=200 if ok else 503, content={"status": "ready" if ok else "not_ready",
                                                                 "checks": checks})


@router.get("/health/providers", summary="Provider configuration and connectivity (admin)")
async def providers(container: ContainerDep, settings: SettingsDep, _: AdminDep) -> dict[str, object]:
    results: list[Any] = await asyncio.gather(
        container.llm.health_check(), container.jev.health_check(), container.whatsapp.health_check(),
        return_exceptions=True,
    )
    llm, jev, wa = results

    def safe(v: object) -> object:
        return v if isinstance(v, dict) else {"ok": False, "error": type(v).__name__}

    return {
        "llm": {"configured_provider": settings.llm_provider, "mock": settings.use_llm_mock, **safe(llm)},  # type: ignore[dict-item]
        "jev": safe(jev),
        "whatsapp": safe(wa),
        "embeddings": {"provider": container.embedder.name},
        "queue": settings.queue_backend,
    }


@router.get("/metrics", include_in_schema=False)
async def metrics_endpoint(settings: SettingsDep, authorization: str | None = Header(default=None)) -> Response:
    if settings.metrics_token:
        supplied = (authorization or "").removeprefix("Bearer ").strip()
        if not constant_time_equals(supplied, settings.metrics_token):
            raise HTTPException(status_code=401)
    elif settings.is_production:
        raise HTTPException(status_code=404)
    return PlainTextResponse(metrics.render_prometheus(), media_type="text/plain; version=0.0.4")
