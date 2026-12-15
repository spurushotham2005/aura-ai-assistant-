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
