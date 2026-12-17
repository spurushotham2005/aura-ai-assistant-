"""Guest Mode (Try Without Login) API routes with atomic server-side quota enforcement."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings
from app.core.exceptions import AuraError, sanitize_error_message
from app.db.auth_repository import AuthRepository
from app.routers.deps import (
    GUEST_COOKIE_NAME,
    extract_client_meta,
    get_app_settings,
    get_auth_rate_limiter,
    get_auth_repo,
    get_provider_router,
    set_guest_cookie,
)
from app.services.provider_router import MultiProviderLLMService
from app.services.rate_limiter import PersistentAuthRateLimiter
from app.services.request_classifier import classify_request
from app.services.security import generate_opaque_token, hash_token, now_iso

router = APIRouter(prefix="/api/guest", tags=["guest"])

GUEST_SYSTEM_PROMPT = (
    "You are AURA AI, a helpful, clear, and thoughtful AI assistant helping a guest visitor.\n"
    "Respond naturally like ChatGPT: prefer well-spaced paragraphs, clear headings, bullet points, "
    "and numbered steps where helpful. Use Markdown tables ONLY when comparing structured options. "
    "For coding questions, explain the idea briefly before showing syntax-highlighted code blocks.\n"
    "Never generate SVG, HTML, CSS, or code as a substitute for a requested image. "
    "Do not claim to access saved personal memory, files, chat history, or account settings in guest mode."
)

_MAX_GUEST_HISTORY_TURNS = 6
_MAX_GUEST_HISTORY_CHARS = 1200


class GuestHistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)


class GuestChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(..., min_length=1, max_length=4000)
    history: list[GuestHistoryItem] = Field(default_factory=list, max_length=12)
    provider: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=120)
    speed_mode: str | None = Field(default=None, max_length=24)
    document_ids: list[str] = Field(default_factory=list)
    research_mode: str | None = Field(default=None, max_length=40)


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _public_guest_payload(session: dict[str, Any]) -> dict[str, Any]:
    return {
        "requests_used": int(session["requests_used"]),
        "request_limit": int(session["request_limit"]),
        "remaining": int(session["remaining"]),
        "exhausted": bool(session["exhausted"]),
    }


def _guest_ip_hash(ip_addr: str) -> str:
    return hash_token(f"guest_ip:{ip_addr or 'local'}")


@router.get("/status")
async def get_guest_mode_status(
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    cfg = await auth_repo.get_guest_config()
    return {
        "enabled": bool(cfg["enabled"]),
        "request_limit": int(cfg["request_limit"]),
    }


@router.post("/start")
async def start_guest_session(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    auth_repo: AuthRepository = Depends(get_auth_repo),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
) -> dict[str, Any]:
    cfg = await auth_repo.get_guest_config()
    if not cfg["enabled"]:
        raise AuraError(
            "Guest mode is currently disabled. Please sign in or create a free account to use AURA AI.",
            code="GUEST_MODE_DISABLED",
            status_code=403,
        )

    effective_limit = int(cfg["request_limit"])
    raw_existing = (request.cookies.get(GUEST_COOKIE_NAME) or "").strip()
    if raw_existing:
        existing = await auth_repo.get_guest_session_by_token(
            raw_existing,
            effective_limit=effective_limit,
        )
        # Reuse existing active or exhausted guest session so clicking "Continue as Guest"
        # cannot reset a visitor's quota.
        if existing is not None and existing["status"] in ("active", "exhausted"):
            set_guest_cookie(response, settings=settings, raw_guest_token=raw_existing)
            return {
                "active": True,
                "enabled": True,
                "guest": _public_guest_payload(existing),
            }

    ip_addr, ua = extract_client_meta(request)
    ip_hash = _guest_ip_hash(ip_addr)
    since_iso = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    _rl, recent_from_ip = await asyncio.gather(
        limiter.check_rate_limit(
            "guest_start",
            ip_addr or "local",
            max_requests=10,
            window_seconds=3600,
            detail_label="guest session creation",
        ),
        auth_repo.count_recent_guest_sessions_by_ip(ip_hash, since_iso=since_iso),
    )
    if recent_from_ip >= 12:
        raise AuraError(
            "Too many guest sessions started from this network today. Please sign in or create a free account.",
            code="GUEST_IP_LIMIT_EXCEEDED",
            status_code=429,
        )

    raw_token = generate_opaque_token(32)
    created = await auth_repo.create_guest_session(
        raw_token=raw_token,
        request_limit=effective_limit,
        ip_hash=ip_hash,
        user_agent=ua,
    )
    set_guest_cookie(response, settings=settings, raw_guest_token=raw_token)
    return {
        "active": True,
        "enabled": True,
        "guest": _public_guest_payload(created),
    }


@router.get("/session")
async def get_guest_session_status(
    request: Request,
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> dict[str, Any]:
    cfg = await auth_repo.get_guest_config()
    effective_limit = int(cfg["request_limit"])
    raw_token = (request.cookies.get(GUEST_COOKIE_NAME) or "").strip()
    if not raw_token:
        return {
            "active": False,
            "enabled": bool(cfg["enabled"]),
            "requests_used": 0,
            "request_limit": effective_limit,
            "remaining": effective_limit,
            "exhausted": False,
        }

    session = await auth_repo.get_guest_session_by_token(
        raw_token,
        effective_limit=effective_limit,
    )
    if session is None or session["status"] not in ("active", "exhausted"):
        return {
            "active": False,
            "enabled": bool(cfg["enabled"]),
            "requests_used": 0,
            "request_limit": effective_limit,
            "remaining": effective_limit,
            "exhausted": False,
        }

    return {
        "active": True,
        "enabled": bool(cfg["enabled"]),
        **_public_guest_payload(session),
    }


@router.post("/chat/stream")
async def guest_chat_stream(
    payload: GuestChatRequest,
    request: Request,
    auth_repo: AuthRepository = Depends(get_auth_repo),
    limiter: PersistentAuthRateLimiter = Depends(get_auth_rate_limiter),
    provider_router: MultiProviderLLMService = Depends(get_provider_router),
):
    """Stream an ephemeral guest AI response while atomically enforcing the server-side quota."""
    cfg = await auth_repo.get_guest_config()
    if not cfg["enabled"]:
        raise AuraError(
            "Guest mode is currently disabled. Please sign in or create an account to continue.",
            code="GUEST_MODE_DISABLED",
            status_code=403,
        )
    effective_limit = int(cfg["request_limit"])

    raw_token = (request.cookies.get(GUEST_COOKIE_NAME) or "").strip()
    guest = (
        await auth_repo.get_guest_session_by_token(raw_token, effective_limit=effective_limit)
        if raw_token
        else None
    )
    if guest is None or guest["status"] not in ("active", "exhausted"):
        raise AuraError(
            "Your guest session has expired. Please start a guest session or sign in.",
            code="GUEST_SESSION_REQUIRED",
            status_code=401,
        )

    ip_addr, _ua = extract_client_meta(request)
    await limiter.check_rate_limit(
        "guest_chat_ip",
        ip_addr or "local",
        max_requests=30,
        window_seconds=60,
        detail_label="guest chat",
    )

    clean_message = payload.message.strip()
    if not clean_message:
        raise AuraError("Please enter a message.", code="EMPTY_MESSAGE", status_code=400)

    # Restrict expensive / account-only capabilities before decrementing guest quota.
    if payload.document_ids:
        raise AuraError(
            "Document uploads and analysis require a free account. Sign in or create an account to unlock this feature.",
            code="GUEST_FEATURE_RESTRICTED",
            status_code=403,
            details={"feature": "documents"},
        )
    if (payload.research_mode or "").strip():
        raise AuraError(
            "Deep web research requires a free account. Sign in or create an account to unlock this feature.",
            code="GUEST_FEATURE_RESTRICTED",
            status_code=403,
            details={"feature": "research"},
        )

    classification = classify_request(clean_message)
    if classification.category in ("image_generation", "image_edit"):
        raise AuraError(
            "Image generation requires a free account. Sign in or create an account to generate images with AURA AI.",
            code="GUEST_FEATURE_RESTRICTED",
            status_code=403,
            details={"feature": "image_generation"},
        )

    # Resolve routing plan first so unsupported provider names fail cleanly without consuming quota.
    plan = await provider_router.plan_execution(
        user_message=clean_message,
        requested_provider=payload.provider,
        requested_model=payload.model,
        requested_speed_mode=payload.speed_mode,
        agent_id="conversational",
        estimated_tokens=max(64, len(clean_message) // 4),
        classification=classification,
    )

    # Atomic cross-provider decrement: switching providers/models cannot bypass this cap.
    consumed = await auth_repo.consume_guest_request_atomic(
        guest["id"],
        effective_limit=effective_limit,
    )
    if consumed is None:
        return JSONResponse(
            status_code=429,
            content={
                "error": {
                    "code": "GUEST_LIMIT_REACHED",
                    "message": "You've reached your free guest limit! Sign in or create an account to continue.",
                    "details": {
                        "requests_used": int(guest["requests_used"]),
                        "request_limit": effective_limit,
                        "remaining": 0,
                        "exhausted": True,
                    },
                }
            },
        )

    sanitized_messages: list[dict[str, str]] = [{"role": "system", "content": GUEST_SYSTEM_PROMPT}]
    for item in payload.history[-_MAX_GUEST_HISTORY_TURNS:]:
        text = item.content.strip()[:_MAX_GUEST_HISTORY_CHARS]
        if text:
            sanitized_messages.append({"role": item.role, "content": text})
    sanitized_messages.append({"role": "user", "content": clean_message})

    guest_usage_info = _public_guest_payload(consumed)
    started = time.perf_counter()
    guest_id = consumed["id"]

    async def event_generator():
        effective_provider = plan.primary_provider
        effective_model = plan.primary_model
        fallback_used = False
        full_text_parts: list[str] = []
        prompt_tokens = 0
        completion_tokens = 0
        emitted_any = False

        yield _format_sse(
            "routing",
            {
                "conversation_id": None,
                "agent_id": "guest",
                "agent_name": "AURA Guest Chat",
                "provider": effective_provider,
                "model": effective_model,
                "model_mode": plan.mode,
                "speed_mode": plan.speed_mode,
                "strategy_reason": plan.reason,
                "guest_usage": guest_usage_info,
            },
        )

        try:
            primary_client = provider_router.get_client(effective_provider)
            try:
                async for chunk in primary_client.stream_chat(
                    messages=sanitized_messages,
                    model=effective_model,
                    temperature=0.6,
                    max_tokens=900,
                ):
                    if chunk.delta:
                        emitted_any = True
                        full_text_parts.append(chunk.delta)
                        yield _format_sse("token", {"delta": chunk.delta})
                    if chunk.is_final:
                        prompt_tokens = max(prompt_tokens, int(chunk.prompt_tokens or 0))
                        completion_tokens = max(completion_tokens, int(chunk.completion_tokens or 0))
            except Exception as primary_exc:
                err_text = sanitize_error_message(str(primary_exc))
                provider_router.health.record_model_failure(
                    effective_model,
                    error=err_text,
                    hard_error=getattr(primary_exc, "status_code", None) in (401, 402),
                    provider=effective_provider,
                )
                live_catalog = await provider_router.list_all_models(
                    refresh=False,
                    include_unavailable=False,
                )
                fb = (
                    provider_router.get_auto_fallback(
                        plan,
                        effective_provider,
                        catalog=live_catalog,
                    )
                    if not emitted_any
                    else None
                )
                if fb is None:
                    raise
                fb_provider, fb_model = fb
                fallback_used = True
                effective_provider = fb_provider
                effective_model = fb_model
                yield _format_sse(
                    "status",
                    {"stage": "fallback", "message": "Switching to an available model..."},
                )
                fb_client = provider_router.get_client(fb_provider)
                async for chunk in fb_client.stream_chat(
                    messages=sanitized_messages,
                    model=fb_model,
                    temperature=0.6,
                    max_tokens=900,
                ):
                    if chunk.delta:
                        emitted_any = True
                        full_text_parts.append(chunk.delta)
                        yield _format_sse("token", {"delta": chunk.delta})
                    if chunk.is_final:
                        prompt_tokens = max(prompt_tokens, int(chunk.prompt_tokens or 0))
                        completion_tokens = max(completion_tokens, int(chunk.completion_tokens or 0))

            full_text = "".join(full_text_parts)
            if prompt_tokens == 0:
                prompt_tokens = max(16, sum(len(m["content"]) for m in sanitized_messages) // 4)
            if completion_tokens == 0:
                completion_tokens = max(1, len(full_text) // 4)
            total_tokens = prompt_tokens + completion_tokens
            latency_ms = int((time.perf_counter() - started) * 1000)

            await asyncio.gather(
                auth_repo.record_guest_usage(
                    guest_id=guest_id,
                    provider=effective_provider,
                    model=effective_model,
                    total_tokens=total_tokens,
                ),
                auth_repo.log_ai_usage(
                    user_id=None,
                    conversation_id=None,
                    agent_id="guest",
                    provider=effective_provider,
                    model=effective_model,
                    feature="guest_chat",
                    success=True,
                    latency_ms=latency_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                ),
                return_exceptions=True,
            )

            yield _format_sse(
                "done",
                {
                    "conversation_id": None,
                    "message": {
                        "id": f"guest-msg-{uuid.uuid4()}",
                        "role": "assistant",
                        "content": full_text,
                        "agent_id": "guest",
                        "provider": effective_provider,
                        "model": effective_model,
                        "created_at": now_iso(),
                    },
                    "routing": {
                        "provider": effective_provider,
                        "model": effective_model,
                        "fallback_used": fallback_used,
                        "speed_mode": plan.speed_mode,
                    },
                    "usage": {
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "total_tokens": total_tokens,
                        "latency_ms": latency_ms,
                    },
                    "guest_usage": guest_usage_info,
                },
            )
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            err_code = str(getattr(exc, "code", None) or "GUEST_CHAT_ERROR")
            err_msg = sanitize_error_message(
                getattr(exc, "message", None) or str(exc) or "Could not complete guest response."
            )
            await auth_repo.log_ai_usage(
                user_id=None,
                conversation_id=None,
                agent_id="guest",
                provider=effective_provider,
                model=effective_model,
                feature="guest_chat",
                success=False,
                error_code=err_code,
                latency_ms=latency_ms,
            )
            refunded_info = guest_usage_info
            if not emitted_any:
                await auth_repo.refund_guest_request(guest_id, effective_limit=effective_limit)
                refreshed = await auth_repo.get_guest_session_by_token(
                    raw_token,
                    effective_limit=effective_limit,
                )
                if refreshed is not None:
                    refunded_info = _public_guest_payload(refreshed)
            yield _format_sse(
                "error",
                {
                    "code": err_code,
                    "message": err_msg,
                    "guest_usage": refunded_info,
                },
            )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
