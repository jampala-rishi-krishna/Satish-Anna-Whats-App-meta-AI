"""AI administration: status, usage, dry-run testing, reprocessing and runtime settings."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import Integer, cast, func, select

from app.api.deps import AdminDep, ContainerDep, SessionDep, StaffDep
from app.models import AIInteractionLog
from app.models.base import utcnow
from app.schemas.ai import AIReprocessRequest, AISettingsRead, AISettingsUpdate, AITestRequest, OrchestrationResult
from app.services.ai.prompt_builder import load_prompt
from app.services.ai.settings_store import load_runtime_settings, update_runtime_settings
from app.services.audit import record_audit

router = APIRouter(prefix="/ai", tags=["ai"])


@router.get("/status")
async def ai_status(session: SessionDep, _: StaffDep, container: ContainerDep) -> dict[str, Any]:
    s = container.settings
    rs = await load_runtime_settings(session, s)
    return {
        "llm": {"provider": container.llm.name, "model": container.llm.model, "mock": s.use_llm_mock},
        "jev": {"enabled": container.jev.enabled, "model": s.jev_model},
        "whatsapp": {"mock": container.whatsapp.is_mock},
        "embeddings": container.embedder.name,
        "prompt_version": load_prompt(s.prompt_file).version,
        "runtime_settings": rs.as_dict(),
    }


@router.get("/usage", summary="Provider usage, success rate and latency")
async def ai_usage(session: SessionDep, _: StaffDep, days: int = Query(7, ge=1, le=90)) -> dict[str, Any]:
    since = utcnow() - timedelta(days=days)
    rows = await session.execute(
        select(
            AIInteractionLog.provider, AIInteractionLog.operation, func.count(),
            func.sum(cast(AIInteractionLog.success, Integer)), func.avg(AIInteractionLog.latency_ms),
            func.sum(AIInteractionLog.input_tokens), func.sum(AIInteractionLog.output_tokens),
        ).where(AIInteractionLog.created_at >= since)
        .group_by(AIInteractionLog.provider, AIInteractionLog.operation)
    )
    return {
        "since": since.isoformat(),
        "providers": [
            {"provider": p, "operation": op, "calls": int(n), "success_rate": round((ok or 0) / n, 3) if n else None,
             "avg_latency_ms": round(float(lat), 1) if lat is not None else None,
             "input_tokens": int(it or 0), "output_tokens": int(ot or 0)}
            for p, op, n, ok, lat, it, ot in rows.all()
        ],
    }


@router.post("/test", response_model=OrchestrationResult, summary="Dry-run the AI pipeline (nothing is sent)")
async def ai_test(body: AITestRequest, session: SessionDep, _: AdminDep, container: ContainerDep) -> OrchestrationResult:
    return await container.orchestrator(session).preview(body.message, body.history, body.language)


@router.post("/reprocess/{message_id}", response_model=OrchestrationResult,
             summary="Re-run AI on an inbound message (dry run unless send=true; never double-sends)")
async def ai_reprocess(message_id: uuid.UUID, session: SessionDep, user: AdminDep, container: ContainerDep,
                       body: AIReprocessRequest | None = None) -> OrchestrationResult:
    body = body or AIReprocessRequest()
    record_audit(session, actor_id=user.id, action="ai.reprocess", entity_type="message", entity_id=message_id,
                 details={"send": body.send})
    await session.commit()
    return await container.orchestrator(session).reprocess(message_id, body.send)


@router.get("/settings", response_model=AISettingsRead)
async def get_ai_settings(session: SessionDep, _: StaffDep, container: ContainerDep) -> AISettingsRead:
    return AISettingsRead(values=(await load_runtime_settings(session, container.settings)).as_dict())


@router.post("/settings", response_model=AISettingsRead, summary="Update runtime AI settings (admin)")
async def set_ai_settings(body: AISettingsUpdate, session: SessionDep, user: AdminDep,
                          container: ContainerDep) -> AISettingsRead:
    updates = body.model_dump(exclude_none=True)
    record_audit(session, actor_id=user.id, action="ai.settings", entity_type="app_settings", details=updates)
    await update_runtime_settings(session, updates, user.id)
    return AISettingsRead(values=(await load_runtime_settings(session, container.settings)).as_dict())
