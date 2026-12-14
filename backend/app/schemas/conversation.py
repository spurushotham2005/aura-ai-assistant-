"""Pydantic schemas for conversations and messages."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ConversationCreate(BaseModel):
    title: str = Field(default="New Conversation", max_length=160)
    default_agent: str = Field(default="auto", max_length=40)
    model: str | None = Field(default=None, max_length=120)


class ConversationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    default_agent: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=120)
    is_pinned: bool | None = None


class ConversationOut(BaseModel):
    id: str
    title: str
    default_agent: str
    model: str
    is_pinned: bool
    message_count: int = 0
    created_at: str
    updated_at: str


class MessageOut(BaseModel):
    id: str
    conversation_id: str
    role: str
    content: str
    agent_id: str | None = None
    model: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class ConversationDetailOut(BaseModel):
    conversation: ConversationOut
    messages: list[MessageOut]
