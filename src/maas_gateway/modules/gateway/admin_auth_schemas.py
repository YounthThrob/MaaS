"""Pydantic schemas for admin console user authentication and session endpoints (GW-02)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AdminLoginRequest(BaseModel):
    """Credentials payload for POST /admin/v1/auth/login."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    remember_me: bool = True


class AdminUserResponse(BaseModel):
    """Sanitized administrator profile (never exposes password_hash)."""

    id: str
    username: str
    display_name: str
    role: str
    status: str
    last_login_at: datetime | None
    created_at: datetime


class AdminLoginResponse(BaseModel):
    """Short-lived session token and user profile returned on successful login."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_at: datetime
    expires_in: int
    user: AdminUserResponse


class AdminChangePasswordRequest(BaseModel):
    """Payload for POST /admin/v1/auth/change-password."""

    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)
