"""Health and model catalog endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.config import Settings
from app.db.database import Database
from app.routers.deps import (
    get_app_settings,
    get_database,
    get_groq_service,
    get_pollinations_service,
    get_provider_router,
    get_sarvam_service,
)
from app.schemas.chat import DatabaseHealthResponse, HealthResponse, ModelInfo, ProvidersCatalogResponse
from app.services.groq_client import GroqClientService
from app.services.pollinations_client import PollinationsClientService
from app.services.provider_router import MultiProviderLLMService
from app.services.sarvam_client import SarvamClientService

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    settings: Settings = Depends(get_app_settings),
    db: Database = Depends(get_database),
    groq: GroqClientService = Depends(get_groq_service),
    sarvam: SarvamClientService = Depends(get_sarvam_service),
    pollinations: PollinationsClientService = Depends(get_pollinations_service),
) -> HealthResponse:
    db_ok = await db.ping()
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        app_name=settings.app_name,
        tagline="Intelligence Beyond Imagination.",
        groq_configured=groq.is_configured,
        sarvam_configured=sarvam.is_configured,
        pollinations_configured=pollinations.is_configured,
        jina_configured=settings.is_jina_configured,
        tavily_configured=settings.is_jina_configured or settings.is_tavily_configured,
        database="connected" if db_ok else "error",
        database_backend=db.backend,
        default_model=settings.default_groq_model,
        default_sarvam_model=settings.default_sarvam_model,
    )


@router.get("/health/db", response_model=DatabaseHealthResponse)
async def database_health_check(
    db: Database = Depends(get_database),
) -> DatabaseHealthResponse:
    """Report database connectivity, pool health, and schema readiness without exposing credentials."""
    details = await db.health_details()
    return DatabaseHealthResponse(**details)


@router.get("/models", response_model=list[ModelInfo])
async def list_models(
    refresh: bool = False,
    available_only: bool = True,
    provider_router: MultiProviderLLMService = Depends(get_provider_router),
) -> list[ModelInfo]:
    items = await provider_router.list_all_models(
        refresh=refresh,
        include_unavailable=not available_only,
    )
    return [ModelInfo(**item) for item in items]


@router.get("/providers", response_model=ProvidersCatalogResponse)
async def list_providers(
    refresh: bool = False,
    provider_router: MultiProviderLLMService = Depends(get_provider_router),
) -> ProvidersCatalogResponse:
    payload = await provider_router.get_provider_status(refresh=refresh)
    return ProvidersCatalogResponse(**payload)
