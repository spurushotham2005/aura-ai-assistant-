"""Pydantic schemas for the Stage 11 Founder/Admin Governance Console."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AdminUserStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["active", "suspended"]
    reason: str = Field(default="", max_length=300)


class AdminUserRoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["USER", "ADMIN"]
    reason: str = Field(default="", max_length=300)


class AdminUserDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=5, max_length=300)


class AdminSupportInspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_reason: str = Field(..., min_length=10, max_length=400)


class AdminGuestSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    request_limit: int = Field(..., ge=1, le=100)


class AdminQuotaSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    user_daily_tokens: int | None = Field(default=None, ge=100, le=50_000_000)
    user_monthly_tokens: int | None = Field(default=None, ge=100, le=500_000_000)
    admin_exempt: bool | None = None
    admin_daily_tokens: int | None = Field(default=None, ge=1000, le=100_000_000)
    admin_monthly_tokens: int | None = Field(default=None, ge=1000, le=1_000_000_000)
    image_token_cost: int | None = Field(default=None, ge=100, le=100_000)
    research_token_reserve: int | None = Field(default=None, ge=100, le=100_000)


class AdminUserQuotaOverrideUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    daily_token_limit: int | None = Field(default=None, ge=0, le=50_000_000)
    monthly_token_limit: int | None = Field(default=None, ge=0, le=500_000_000)
    exempt: bool = False
