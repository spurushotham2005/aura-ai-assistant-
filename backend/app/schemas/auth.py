"""Pydantic request and response schemas for authentication, verification, and user profile."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class UserSafeOut(BaseModel):
    id: str
    full_name: str
    email: str | None = None
    phone_number: str | None = None
    role: Literal["USER", "ADMIN", "SUPER_ADMIN"]
    status: Literal["active", "suspended", "deleted"]
    email_verified: bool
    phone_verified: bool
    avatar_url: str = ""
    is_founder: bool = False
    has_password: bool = True
    last_login_at: str | None = None
    created_at: str


class AuthProvidersStatusOut(BaseModel):
    product_name: str
    google_oauth_configured: bool
    email_configured: bool
    email_provider: str
    sms_configured: bool
    guest_mode_enabled: bool = True
    guest_request_limit: int = 5
    missing_setup: dict[str, list[str]]


class SessionStatusOut(BaseModel):
    authenticated: bool
    user: UserSafeOut | None = None
    csrf_token: str | None = None
    is_admin_session: bool = False


class EmailRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=180)
    phone_number: str | None = Field(default=None, max_length=24)
    password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)


class EmailVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=5, max_length=180)
    code: str = Field(..., min_length=4, max_length=16)


class EmailTargetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=5, max_length=180)


class EmailLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=5, max_length=180)
    password: str = Field(..., min_length=1, max_length=128)
    challenge_token: str | None = Field(default=None, max_length=2048)
    challenge_answer: str | None = Field(default=None, max_length=32)


class PhoneOtpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: str = Field(..., min_length=8, max_length=24)
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    challenge_token: str | None = Field(default=None, max_length=2048)
    challenge_answer: str | None = Field(default=None, max_length=32)


class PhoneOtpVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: str = Field(..., min_length=8, max_length=24)
    code: str = Field(..., min_length=4, max_length=12)
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    challenge_token: str | None = Field(default=None, max_length=2048)
    challenge_answer: str | None = Field(default=None, max_length=32)


class PasswordResetConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str | None = Field(default=None, min_length=16, max_length=256)
    email: str | None = Field(default=None, min_length=5, max_length=180)
    code: str | None = Field(default=None, min_length=4, max_length=16)
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)


class GoogleCallbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=4, max_length=2048)
    state: str = Field(..., min_length=10, max_length=2048)


class ProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(..., min_length=2, max_length=120)
    avatar_url: str | None = Field(default=None, max_length=500)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str | None = Field(default=None, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str = Field(..., min_length=8, max_length=128)


class ProfileDetailResponse(BaseModel):
    user: UserSafeOut
    identities: list[dict[str, Any]]
    workspace_counts: dict[str, int]
    login_history: list[dict[str, Any]]
    active_sessions: list[dict[str, Any]] = []
