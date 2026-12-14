"""Pydantic schemas for Pollinations AI image generation and catalog endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ImageModelInfo(BaseModel):
    id: str
    label: str
    publisher: str = "Pollinations"
    aliases: list[str] = Field(default_factory=list)
    description: str = ""
    paid_only: bool = False
    available: bool = True
    configured: bool = True
    provider: str = "pollinations"


class ImageModelsCatalogResponse(BaseModel):
    configured: bool
    status: str
    default_model: str
    error: str | None = None
    models: list[ImageModelInfo] = Field(default_factory=list)


class ImageGenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=1500)
    model: str | None = Field(default=None, max_length=140)
    width: int = Field(default=1024, ge=256, le=1536)
    height: int = Field(default=1024, ge=256, le=1536)
    seed: int | None = Field(default=None, ge=0, le=2147483647)
    conversation_id: str | None = None


class GeneratedImageMeta(BaseModel):
    id: str
    conversation_id: str
    prompt: str
    model: str
    mime_type: str
    width: int
    height: int
    size_bytes: int
    url: str
    download_url: str
    latency_ms: int


class ImageGenerateResponse(BaseModel):
    conversation_id: str
    conversation_title: str
    user_message: dict[str, Any]
    message: dict[str, Any]
    image: GeneratedImageMeta
