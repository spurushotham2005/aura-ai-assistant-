"""FastAPI application factory for AURA AI."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.agents.orchestrator import AuraOrchestrator
from app.agents.registry import AgentRegistry
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging_config import configure_logging
from app.db.database import Database
from app.routers import admin, agents, auth, chat, conversations, documents, guest, health, images, memory, productivity, research, voice
from app.services.delivery_providers import (
    EmailDeliveryService,
    GoogleOAuthService,
    SmsDeliveryService,
)
from app.services.groq_client import GroqClientService
from app.services.image_manager import ImageGenerationManager
from app.services.pollinations_client import PollinationsClientService
from app.services.provider_manager import AIProviderManager
from app.services.provider_router import MultiProviderLLMService
from app.services.rate_limiter import PersistentAuthRateLimiter
from app.services.research_orchestrator import ResearchOrchestrator
from app.services.sarvam_client import SarvamClientService
from app.services.storage import build_storage_manager
from app.services.web_extractor import WebContentExtractor
from app.services.web_search import JinaSearchService


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    resolved_settings = settings or get_settings()
    logger = configure_logging()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database.from_settings(resolved_settings)
        await db.connect()
        await db.seed_stage11_defaults(resolved_settings)

        email_service = EmailDeliveryService(resolved_settings)
        sms_service = SmsDeliveryService(resolved_settings)
        google_oauth_service = GoogleOAuthService(resolved_settings)
        auth_rate_limiter = PersistentAuthRateLimiter(db, redis_url=resolved_settings.redis_url)

        groq_service = GroqClientService(resolved_settings)
        sarvam_service = SarvamClientService(resolved_settings)
        pollinations_service = PollinationsClientService(resolved_settings)
        provider_manager = AIProviderManager(
            settings=resolved_settings,
            groq=groq_service,
            sarvam=sarvam_service,
            pollinations=pollinations_service,
        )
        storage_manager = build_storage_manager(resolved_settings)
        image_manager = ImageGenerationManager(
            settings=resolved_settings,
            pollinations=pollinations_service,
            storage=storage_manager,
        )
        provider_router = MultiProviderLLMService(
            settings=resolved_settings,
            groq=groq_service,
            sarvam=sarvam_service,
            pollinations=pollinations_service,
            provider_manager=provider_manager,
        )
        search_service = JinaSearchService(resolved_settings)
        web_extractor = WebContentExtractor(resolved_settings)
        research_orchestrator = ResearchOrchestrator(
            settings=resolved_settings,
            groq=groq_service,
            sarvam=sarvam_service,
            search_service=search_service,
            extractor=web_extractor,
            provider_router=provider_router,
        )
        registry = AgentRegistry.create_default()
        orchestrator = AuraOrchestrator(
            settings=resolved_settings,
            registry=registry,
            groq=groq_service,
            sarvam=sarvam_service,
            provider_router=provider_router,
            research_orchestrator=research_orchestrator,
            image_manager=image_manager,
        )

        app.state.settings = resolved_settings
        app.state.db = db
        app.state.email_service = email_service
        app.state.sms_service = sms_service
        app.state.google_oauth_service = google_oauth_service
        app.state.auth_rate_limiter = auth_rate_limiter
        app.state.groq = groq_service
        app.state.sarvam = sarvam_service
        app.state.pollinations = pollinations_service
        app.state.provider_manager = provider_manager
        app.state.storage = storage_manager
        app.state.image_manager = image_manager
        app.state.provider_router = provider_router
        app.state.search_service = search_service
        app.state.web_extractor = web_extractor
        app.state.research_orchestrator = research_orchestrator
        app.state.registry = registry
        app.state.orchestrator = orchestrator

        logger.info(
            "AURA AI started | env=%s | db=%s (%s) | groq=%s | sarvam=%s | pollinations=%s | jina=%s | model=%s | agents=%d",
            resolved_settings.app_env,
            db.backend,
            db.provider,
            groq_service.is_configured,
            sarvam_service.is_configured,
            pollinations_service.is_configured,
            search_service.is_configured,
            resolved_settings.default_groq_model,
            len(registry.list_definitions()),
        )

        try:
            yield
        finally:
            await storage_manager.close()
            await pollinations_service.close()
            await sarvam_service.close()
            await groq_service.close()
            await auth_rate_limiter.close()
            await db.disconnect()
            logger.info("AURA AI shut down cleanly")

    app = FastAPI(
        title=resolved_settings.app_name,
        description="AURA AI — Intelligence Beyond Imagination.",
        version="0.1.0",
        lifespan=lifespan,
    )

    perf_logger = logging.getLogger("aura.perf")

    @app.middleware("http")
    async def request_timing_middleware(request: Request, call_next):
        req_id = (request.headers.get("x-request-id") or "").strip()[:48] or uuid.uuid4().hex[:12]
        request.state.request_id = req_id
        t0 = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.1f}"
        if request.url.path.startswith("/api/"):
            perf_logger.info(
                "req_id=%s method=%s path=%s status=%d ttfb_or_total_ms=%.1f",
                req_id,
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
            )
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "X-Response-Time-Ms"],
    )

    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(auth.google_redirect_router)
    app.include_router(admin.router)
    app.include_router(guest.router)
    app.include_router(agents.router)
    app.include_router(conversations.router)
    app.include_router(chat.router)
    app.include_router(images.router)
    app.include_router(documents.router)
    app.include_router(productivity.router)
    app.include_router(memory.router)
    app.include_router(research.router)
    app.include_router(voice.router)

    return app


app = create_app()
