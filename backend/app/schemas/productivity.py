"""Pydantic schemas for personal productivity tasks, notes, and reminders."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ProductivityItemCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    kind: Literal["task", "note", "reminder"] = "task"
    details: str = Field(default="", max_length=2000)
    status: Literal["pending", "in_progress", "done"] = "pending"
    priority: Literal["low", "medium", "high"] = "medium"
    due_at: str | None = Field(default=None, max_length=64)
    conversation_id: str | None = None


class ProductivityItemUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    details: str | None = Field(default=None, max_length=2000)
    status: Literal["pending", "in_progress", "done"] | None = None
    priority: Literal["low", "medium", "high"] | None = None
    due_at: str | None = Field(default=None, max_length=64)


class ProductivityItemOut(BaseModel):
    id: str
    conversation_id: str | None = None
    kind: str
    title: str
    details: str
    status: str
    priority: str
    due_at: str | None = None
    created_at: str
    updated_at: str
