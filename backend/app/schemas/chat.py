"""Pydantic schemas for chat streaming, agents, models, and health checks."""

from __future__ import annotations

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    app_name: str
    tagline: str
    groq_configured: bool
    sarvam_configured: bool = False
    pollinations_configured: bool = False
    jina_configured: bool = False
    tavily_configured: bool = False
    database: str
    database_backend: str = "sqlite"
    default_model: str
    default_sarvam_model: str = ""


class DatabaseHealthResponse(BaseModel):
    status: str
    connected: bool
    backend: str
    provider: str
    latency_ms: float
    schema_ready: bool
    rls_enabled: bool | None = None
    pooling: dict[str, int | bool] = Field(default_factory=dict)


class ModelInfo(BaseModel):
    id: str
    label: str
    owned_by: str
    provider: str = "groq"
    tier: str
    available: bool = True
    configured: bool = True
    context_window: int | None = None
    capabilities: list[str] = Field(default_factory=list)
    input_modalities: list[str] = Field(default_factory=lambda: ["text"])
    latency_profile: str = "balanced"
    ttft_ms: float | None = None
    avg_latency_ms: float | None = None
    speed_tiers: list[str] = Field(default_factory=list)
    description: str = ""


class SpeedModeInfo(BaseModel):
    id: str
    label: str
    icon: str
    subtitle: str
    description: str
    recommended_model: dict[str, object] | None = None


class ProviderInfoOut(BaseModel):
    id: str
    name: str
    role: str
    configured: bool
    status: str
    default_model: str | None = None
    models: list[ModelInfo] = Field(default_factory=list)
    error: str | None = None


class ProvidersCatalogResponse(BaseModel):
    default_provider: str = "auto"
    default_model: str = "aura-auto"
    default_speed_mode: str = "aura-auto"
    primary_model: dict[str, object] = Field(default_factory=dict)
    auto_mode: dict[str, object] = Field(default_factory=dict)
    speed_modes: list[SpeedModeInfo] = Field(default_factory=list)
    providers: list[ProviderInfoOut]


class AgentInfo(BaseModel):
    id: str
    name: str
    short_name: str
    tagline: str
    description: str
    accent_color: str
    icon: str
    capabilities: list[str]
    starter_prompts: list[str]


class ChatStreamRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(..., min_length=1, max_length=24000)
    agent_id: str = Field(default="auto", max_length=40)
    provider: str | None = Field(default=None, max_length=24)
    model: str | None = Field(default=None, max_length=120)
    speed_mode: str | None = Field(default=None, max_length=24)
    document_ids: list[str] = Field(default_factory=list)
    research_mode: str | None = Field(default=None, max_length=32)
    voice_mode: bool = False
    voice_language: str | None = Field(default=None, max_length=24)
