"""FastAPI dependencies: DB session, service container, authentication and RBAC."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.constants import StaffRole
from app.core.exceptions import AuthError, ForbiddenError
from app.core.security import decode_token
from app.database.session import get_session
from app.models import StaffUser
from app.services.container import ServiceContainer
from app.workers.queue import JobQueue

_bearer = HTTPBearer(auto_error=False, description="JWT access token from /api/v1/auth/login")

SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_container(request: Request) -> ServiceContainer:
    container: ServiceContainer = request.app.state.container
    return container


def get_queue(request: Request) -> JobQueue:
    queue: JobQueue = request.app.state.queue
    return queue


ContainerDep = Annotated[ServiceContainer, Depends(get_container)]
QueueDep = Annotated[JobQueue, Depends(get_queue)]


async def get_current_staff(
    session: SessionDep,
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> StaffUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthError("Authentication required")
    claims = decode_token(settings, credentials.credentials, "access")
    try:
        user_id = uuid.UUID(str(claims["sub"]))
    except ValueError as exc:
        raise AuthError("Invalid token") from exc
    user = await session.get(StaffUser, user_id)
    if user is None or not user.active or user.token_version != claims.get("ver"):
        raise AuthError("Invalid or revoked token", code="invalid_token")
    return user


async def require_admin(user: Annotated[StaffUser, Depends(get_current_staff)]) -> StaffUser:
    if user.role != StaffRole.ADMIN.value:
        raise ForbiddenError("Admin role required")
    return user


StaffDep = Annotated[StaffUser, Depends(get_current_staff)]
AdminDep = Annotated[StaffUser, Depends(require_admin)]
