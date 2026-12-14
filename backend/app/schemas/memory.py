"""Pydantic schemas for long-term AI memories and personalization preferences."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

MemoryCategory = Literal["Preferences", "Projects", "Goals", "General Context"]
ResponseStyle = Literal["concise", "balanced", "detailed"]
ExplanationLevel = Literal["beginner", "intermediate", "expert"]


class MemoryCreate(BaseModel):
    category: MemoryCategory = "General Context"
    content: str = Field(..., min_length=2, max_length=600)
    importance: int = Field(default=3, ge=1, le=5)
    is_active: bool = True


class MemoryUpdate(BaseModel):
    category: MemoryCategory | None = None
    content: str | None = Field(default=None, min_length=2, max_length=600)
    importance: int | None = Field(default=None, ge=1, le=5)
    is_active: bool | None = None


class MemoryOut(BaseModel):
    id: str
    category: str
    content: str
    source_conversation_id: str | None = None
    importance: int
    is_active: bool
    created_at: str
    updated_at: str


class UserPreferencesUpdate(BaseModel):
    memory_enabled: bool | None = None
    response_style: ResponseStyle | None = None
    preferred_language: str | None = Field(default=None, min_length=2, max_length=64)
    programming_languages: str | None = Field(default=None, max_length=240)
    ongoing_projects: str | None = Field(default=None, max_length=600)
    explanation_level: ExplanationLevel | None = None
    custom_instructions: str | None = Field(default=None, max_length=800)


class UserPreferencesOut(BaseModel):
    memory_enabled: bool
    response_style: str
    preferred_language: str
    programming_languages: str
    ongoing_projects: str
    explanation_level: str
    custom_instructions: str
    updated_at: str
