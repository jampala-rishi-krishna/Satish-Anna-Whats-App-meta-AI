"""Staff authentication: login, refresh, current user."""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import SessionDep, SettingsDep, StaffDep
from app.core.exceptions import AuthError
from app.core.security import create_token, decode_token, hash_password, verify_password
from app.models import StaffUser
from app.models.base import utcnow
from app.schemas.auth import LoginRequest, RefreshRequest, StaffRead, TokenResponse
from app.services.audit import record_audit

router = APIRouter(prefix="/auth", tags=["auth"])

# Equalises timing for unknown emails so login does not reveal which accounts exist.
_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


def _issue(settings, user: StaffUser) -> TokenResponse:  # type: ignore[no-untyped-def]
    access, expires = create_token(settings, subject=str(user.id), token_type="access", role=user.role,  # noqa: S106
                                   token_version=user.token_version)
    refresh, _ = create_token(settings, subject=str(user.id), token_type="refresh", role=user.role,  # noqa: S106
                              token_version=user.token_version)
    return TokenResponse(access_token=access, refresh_token=refresh, expires_at=expires)


@router.post("/login", response_model=TokenResponse, summary="Staff login (email + password)")
async def login(body: LoginRequest, session: SessionDep, settings: SettingsDep) -> TokenResponse:
    user = await session.scalar(select(StaffUser).where(func.lower(StaffUser.email) == body.email.lower()))
    valid = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if user is None or not valid or not user.active:
        raise AuthError("Invalid email or password", code="invalid_credentials")
    user.last_login_at = utcnow()
    record_audit(session, actor_id=user.id, action="auth.login", entity_type="staff_user", entity_id=user.id)
    await session.commit()
    return _issue(settings, user)


@router.post("/refresh", response_model=TokenResponse, summary="Exchange a refresh token")
async def refresh(body: RefreshRequest, session: SessionDep, settings: SettingsDep) -> TokenResponse:
    claims = decode_token(settings, body.refresh_token, "refresh")
    user = await session.get(StaffUser, uuid.UUID(str(claims["sub"])))
    if user is None or not user.active or user.token_version != claims.get("ver"):
        raise AuthError("Invalid or revoked token", code="invalid_token")
    return _issue(settings, user)


@router.post("/logout-all", status_code=204, summary="Revoke all tokens for the current user")
async def logout_all(user: StaffDep, session: SessionDep) -> None:
    user.token_version += 1
    await session.commit()


@router.get("/me", response_model=StaffRead)
async def me(user: StaffDep) -> StaffUser:
    return user
