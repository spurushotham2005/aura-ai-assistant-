"""Shared FastAPI request dependencies accessing app-scoped services and RBAC auth context."""

from __future__ import annotations

import hmac
import time
from typing import Any

from fastapi import Depends, Request, Response, WebSocket

from app.agents.orchestrator import AuraOrchestrator
from app.agents.registry import AgentRegistry
from app.core.config import Settings
from app.core.exceptions import AuraError, ForbiddenError, UnauthorizedError
from app.db.auth_repository import AuthRepository
from app.db.database import Database
from app.db.repository import AuraRepository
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
from app.services.security import hash_token, resolve_client_ip, verify_voice_ws_ticket
from app.services.storage import StorageManager
from app.services.web_extractor import WebContentExtractor
from app.services.web_search import JinaSearchService

SESSION_COOKIE_NAME = "aura_session"
REFRESH_COOKIE_NAME = "aura_refresh"
CSRF_COOKIE_NAME = "aura_csrf"
GUEST_COOKIE_NAME = "aura_guest"
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def set_auth_cookies(
    response: Response,
    *,
    settings: Settings,
    raw_session_token: str,
    raw_refresh_token: str,
    raw_csrf_token: str,
) -> None:
    samesite_policy = settings.resolved_cookie_samesite
    secure_cookie = settings.cookie_secure
    refresh_max_age = max(3600, int(settings.refresh_session_ttl_days) * 86400)
    access_max_age = max(60, int(settings.access_session_ttl_minutes) * 60)

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_session_token,
        max_age=access_max_age,
        httponly=True,
        samesite=samesite_policy,
        secure=secure_cookie,
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_refresh_token,
        max_age=refresh_max_age,
        httponly=True,
        samesite=samesite_policy,
        secure=secure_cookie,
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=raw_csrf_token,
        max_age=refresh_max_age,
        httponly=False,
        samesite=samesite_policy,
        secure=secure_cookie,
        path="/",
    )


def clear_auth_cookies(response: Response, settings: Settings | None = None) -> None:
    kwargs: dict[str, Any] = {"path": "/"}
    if settings is not None:
        kwargs["samesite"] = settings.resolved_cookie_samesite
        kwargs["secure"] = settings.cookie_secure
    response.delete_cookie(key=SESSION_COOKIE_NAME, **kwargs)
    response.delete_cookie(key=REFRESH_COOKIE_NAME, **kwargs)
    response.delete_cookie(key=CSRF_COOKIE_NAME, **kwargs)


def set_guest_cookie(
    response: Response,
    *,
    settings: Settings,
    raw_guest_token: str,
    max_age_seconds: int = 30 * 86400,
) -> None:
    response.set_cookie(
        key=GUEST_COOKIE_NAME,
        value=raw_guest_token,
        max_age=max(3600, int(max_age_seconds)),
        httponly=True,
        samesite=settings.resolved_cookie_samesite,
        secure=settings.cookie_secure,
        path="/",
    )


def clear_guest_cookie(response: Response, settings: Settings | None = None) -> None:
    kwargs: dict[str, Any] = {"path": "/"}
    if settings is not None:
        kwargs["samesite"] = settings.resolved_cookie_samesite
        kwargs["secure"] = settings.cookie_secure
    response.delete_cookie(key=GUEST_COOKIE_NAME, **kwargs)


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> Database:
    return request.app.state.db


def get_repo(request: Request) -> AuraRepository:
    return AuraRepository(request.app.state.db.conn)


def get_auth_repo(request: Request) -> AuthRepository:
    return AuthRepository(request.app.state.db.conn)


def get_email_service(request: Request) -> EmailDeliveryService:
    return request.app.state.email_service


def get_sms_service(request: Request) -> SmsDeliveryService:
    return request.app.state.sms_service


def get_google_oauth_service(request: Request) -> GoogleOAuthService:
    return request.app.state.google_oauth_service


def get_auth_rate_limiter(request: Request) -> PersistentAuthRateLimiter:
    return request.app.state.auth_rate_limiter


def get_groq_service(request: Request) -> GroqClientService:
    return request.app.state.groq


def get_sarvam_service(request: Request) -> SarvamClientService:
    return request.app.state.sarvam


def get_pollinations_service(request: Request) -> PollinationsClientService:
    return request.app.state.pollinations


def get_storage_manager(request: Request) -> StorageManager:
    return request.app.state.storage


def get_provider_manager(request: Request) -> AIProviderManager:
    manager: AIProviderManager = request.app.state.provider_manager
    manager.sync_clients(
        groq=request.app.state.groq,
        sarvam=request.app.state.sarvam,
        pollinations=getattr(request.app.state, "pollinations", None),
    )
    return manager


def get_image_manager(request: Request) -> ImageGenerationManager:
    manager: ImageGenerationManager = request.app.state.image_manager
    manager.pollinations = getattr(request.app.state, "pollinations", manager.pollinations)
    return manager


def get_provider_router(request: Request) -> MultiProviderLLMService:
    router: MultiProviderLLMService = request.app.state.provider_router
    router.sync_clients(
        groq=request.app.state.groq,
        sarvam=request.app.state.sarvam,
        pollinations=getattr(request.app.state, "pollinations", None),
    )
    return router


def get_agent_registry(request: Request) -> AgentRegistry:
    return request.app.state.registry


def get_orchestrator(request: Request) -> AuraOrchestrator:
    orch: AuraOrchestrator = request.app.state.orchestrator
    groq = getattr(request.app.state, "groq", orch.groq)
    sarvam = getattr(request.app.state, "sarvam", orch.sarvam)
    pollinations = getattr(request.app.state, "pollinations", None)
    orch.groq = groq
    orch.sarvam = sarvam
    if pollinations is not None:
        orch.image_manager.pollinations = pollinations
    orch.provider_router.sync_clients(
        groq=groq,
        sarvam=sarvam,
        pollinations=pollinations,
    )
    return orch


def get_search_service(request: Request) -> JinaSearchService:
    return request.app.state.search_service


def get_web_extractor(request: Request) -> WebContentExtractor:
    return request.app.state.web_extractor


def get_research_orchestrator(request: Request) -> ResearchOrchestrator:
    orch: ResearchOrchestrator = request.app.state.research_orchestrator
    orch.groq = request.app.state.groq
    if hasattr(request.app.state, "sarvam"):
        orch.sarvam = request.app.state.sarvam
    if hasattr(request.app.state, "provider_router"):
        orch.provider_router = request.app.state.provider_router
        orch.provider_router.sync_clients(
            groq=request.app.state.groq,
            sarvam=orch.sarvam,
        )
    return orch


def extract_client_meta(request: Request) -> tuple[str, str]:
    settings = getattr(request.app.state, "settings", None)
    trust_proxy = bool(getattr(settings, "trust_proxy_headers", False)) if settings else False
    trusted_proxies = getattr(settings, "trusted_proxies", []) if settings else []
    remote_host = request.client.host if request.client else None
    forwarded = request.headers.get("x-forwarded-for")
    ip_addr = resolve_client_ip(
        remote_host,
        forwarded,
        trust_proxy_headers=trust_proxy,
        trusted_proxies=trusted_proxies,
    )
    ua = (request.headers.get("user-agent") or "")[:260]
    return ip_addr, ua


def _verify_csrf(request: Request, session: dict[str, Any]) -> None:
    if request.method.upper() not in _UNSAFE_METHODS:
        return
    header_csrf = (request.headers.get("x-csrf-token") or "").strip()
    if not header_csrf:
        raise ForbiddenError("Missing CSRF security token.", code="CSRF_TOKEN_MISSING")
    expected_hash = session.get("csrf_token_hash") or ""
    if not hmac.compare_digest(hash_token(header_csrf), expected_hash):
        raise ForbiddenError("Invalid CSRF security token.", code="CSRF_TOKEN_INVALID")


async def _try_refresh_context(
    request: Request,
    response: Response,
    settings: Settings,
    auth_repo: AuthRepository,
) -> tuple[dict[str, Any], dict[str, Any], str | None] | None:
    raw_refresh = (request.cookies.get(REFRESH_COOKIE_NAME) or "").strip()
    if not raw_refresh:
        return None
    ip_addr, ua = extract_client_meta(request)
    rotated = await auth_repo.rotate_refresh_session(
        raw_refresh,
        ip_address=ip_addr,
        user_agent=ua,
        access_ttl_minutes=settings.access_session_ttl_minutes,
        refresh_ttl_days=settings.refresh_session_ttl_days,
    )
    if rotated is None:
        clear_auth_cookies(response, settings=settings)
        return None
    new_sess, new_refresh, new_csrf, sess_meta, user = rotated
    set_auth_cookies(
        response,
        settings=settings,
        raw_session_token=new_sess,
        raw_refresh_token=new_refresh,
        raw_csrf_token=new_csrf,
    )
    return sess_meta, user, new_csrf


async def get_optional_session_context(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    raw_token = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    if raw_token:
        resolved = await auth_repo.get_session_and_user(raw_token)
        if resolved is not None:
            session, user = resolved
            if user.get("status") != "active":
                return None
            request.state.session = session
            request.state.current_user = user
            request.state.refreshed_csrf_token = None
            return session, user

    refreshed = await _try_refresh_context(request, response, settings, auth_repo)
    if refreshed is None:
        return None
    session, user, new_csrf = refreshed
    request.state.session = session
    request.state.current_user = user
    request.state.refreshed_csrf_token = new_csrf
    return session, user


async def get_current_user(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    raw_token = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    raw_refresh = (request.cookies.get(REFRESH_COOKIE_NAME) or "").strip()
    resolved = await auth_repo.get_session_and_user(raw_token) if raw_token else None

    if resolved is None:
        # Do NOT auto-rotate refresh tokens across concurrent resource GETs — parallel requests
        # sharing the old refresh cookie would trip replay detection and revoke the session.
        # GET /api/auth/session and single-flight POST /api/auth/refresh own token rotation.
        if not raw_token and not raw_refresh:
            raise UnauthorizedError("Authentication required. Please sign in to continue.")
        raise UnauthorizedError("Your session has expired or been revoked. Please sign in again.", code="SESSION_EXPIRED")

    session, user = resolved
    if user.get("status") == "suspended":
        raise ForbiddenError("This account has been suspended by an administrator.", code="ACCOUNT_SUSPENDED")
    if user.get("status") != "active":
        raise UnauthorizedError("Account unavailable.")
    _verify_csrf(request, session)
    request.state.session = session
    request.state.current_user = user
    return user


async def get_current_admin(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, Any]:
    ip_addr, _ua = extract_client_meta(request)
    try:
        current_user = await get_current_user(
            request=request,
            response=response,
            settings=settings,
            auth_repo=auth_repo,
        )
    except AuraError:
        await limiter.check_rate_limit(
            "unauth_admin_probe",
            ip_addr or "local",
            max_requests=5,
            window_seconds=60,
            detail_label="Admin Console access",
        )
        raise
    role = current_user.get("role")
    if role not in ("ADMIN", "SUPER_ADMIN"):
        await limiter.check_rate_limit(
            "unauth_admin_probe",
            ip_addr or "local",
            max_requests=5,
            window_seconds=60,
            detail_label="Admin Console access",
        )
        await auth_repo.log_admin_action(
            actor_user_id=current_user["id"],
            actor_email=current_user.get("email") or current_user.get("phone_number") or current_user["id"],
            action="UNAUTHORIZED_ADMIN_ATTEMPT",
            target_type="route",
            target_id=request.url.path,
            details={"role": role},
            ip_address=ip_addr,
        )
        await auth_repo.log_system_event(
            level="SECURITY",
            category="admin",
            message=f"Blocked unauthorized admin access attempt by {current_user.get('email') or current_user['id']} on {request.url.path}",
            user_id=current_user["id"],
            status_code=403,
            path=request.url.path,
        )
        raise ForbiddenError(
            "Administrator privileges are required to access this route.",
            code="ADMIN_ACCESS_REQUIRED",
        )
    if request.method.upper() in _UNSAFE_METHODS:
        await limiter.check_rate_limit(
            "admin_mutation",
            f"{current_user['id']}:{ip_addr}",
            max_requests=20,
            window_seconds=60,
            detail_label="Admin Console write actions",
        )
    else:
        await limiter.check_rate_limit(
            "admin_read",
            f"{current_user['id']}:{ip_addr}",
            max_requests=90,
            window_seconds=60,
            detail_label="Admin Console reads",
        )
    return current_user


async def require_super_admin(
    current_admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    if current_admin.get("role") != "SUPER_ADMIN":
        raise ForbiddenError(
            "SUPER_ADMIN privileges are required for this action.",
            code="SUPER_ADMIN_REQUIRED",
        )
    return current_admin


async def get_ws_current_user(
    websocket: WebSocket,
    *,
    expected_purpose: str | None = None,
) -> dict[str, Any] | None:
    auth_repo = AuthRepository(websocket.app.state.db.conn)

    # 1. Prefer short-lived, single-use signed ticket (?ticket=...) so cross-site
    #    Vercel <-> Render WebSockets authenticate even when third-party cookies are blocked.
    raw_ticket = (websocket.query_params.get("ticket") or "").strip()
    if raw_ticket:
        settings: Settings = websocket.app.state.settings
        claims = verify_voice_ws_ticket(
            settings.auth_secret_key,
            raw_ticket,
            expected_purpose=expected_purpose,
        )
        if claims is None:
            return None
        limiter: PersistentAuthRateLimiter = websocket.app.state.auth_rate_limiter
        exp_ts = int(claims.get("exp") or 0)
        ttl_remaining = max(30, exp_ts - int(time.time()) + 15)
        redeemed = await limiter.consume_one_time_token(
            "voice_ws_jti",
            str(claims["jti"]),
            ttl_seconds=ttl_remaining,
        )
        if not redeemed:
            return None
        user = await auth_repo.get_user_by_id(str(claims["sub"]))
        if user is None or user.get("status") != "active":
            return None
        return user

    # 2. Fallback to first-party HttpOnly session cookie (local dev / same-origin clients).
    raw_token = (websocket.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    if not raw_token:
        return None
    resolved = await auth_repo.get_session_and_user(raw_token)
    if resolved is None:
        return None
    _session, user = resolved
    if user.get("status") != "active":
        return None
    return user
