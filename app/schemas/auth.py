from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.core.constants import StaffRole
from app.core.security import validate_password_strength
from app.schemas.common import ORMModel


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=4096)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_at: datetime


class StaffRead(ORMModel):
    id: uuid.UUID
    email: str
    full_name: str | None
    role: str
    active: bool
    last_login_at: datetime | None
    created_at: datetime


class StaffCreate(BaseModel):
    email: EmailStr
    full_name: str | None = Field(default=None, max_length=255)
    password: str = Field(min_length=12, max_length=256)
    role: StaffRole = StaffRole.STAFF

    @field_validator("password")
    @classmethod
    def _strong(cls, value: str) -> str:
        validate_password_strength(value)
        return value


class StaffUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=255)
    role: StaffRole | None = None
    active: bool | None = None
