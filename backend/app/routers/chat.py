"""Chat completion endpoints (both JSON REST and SSE streaming)."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agents.orchestrator import AuraOrchestrator
from app.core.exceptions import AuraError
from app.db.auth_repository import AuthRepository
from app.db.repository import AuraRepository
from app.routers.deps import get_auth_repo, get_current_user, get_orchestrator, get_repo
from app.schemas.chat import ChatStreamRequest
from app.services.token_manager import estimate_tokens

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatCompletionResponse(BaseModel):
    conversation_id: str
    conversation_title: str
    message: dict[str, Any]
    routing: dict[str, Any] = Field(default_factory=dict)
    usage: dict[str, Any] = Field(default_factory=dict)


def _format_sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("", response_model=ChatCompletionResponse)
async def chat_completion(
    payload: ChatStreamRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    orchestrator: AuraOrchestrator = Depends(get_orchestrator),
    repo: AuraRepository = Depends(get_repo),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> ChatCompletionResponse:
    """Synchronous JSON chat completion wrapper returning the persisted turn and routing info."""
    est_tokens = max(200, estimate_tokens(payload.message) + 300)
    reservation_id = await auth_repo.reserve_user_tokens(
        current_user["id"],
        str(current_user.get("role") or "USER"),
        estimated_tokens=est_tokens,
        feature="chat",
    )
    if reservation_id is None:
        raise AuraError(
            "You have reached your token usage limit. Please wait for your quota to reset or contact an administrator.",
            code="TOKEN_QUOTA_EXCEEDED",
            status_code=429,
        )

    routing_info: dict[str, Any] = {}
    done_payload: dict[str, Any] = {}

    try:
        async for ev in orchestrator.handle_chat_stream(
            repo=repo,
            user_id=current_user["id"],
            conversation_id=payload.conversation_id,
            user_message=payload.message,
            requested_agent=payload.agent_id,
            requested_provider=payload.provider,
            requested_model=payload.model,
            requested_speed_mode=payload.speed_mode,
            document_ids=payload.document_ids,
            research_mode=payload.research_mode,
            voice_mode=payload.voice_mode,
            voice_language=payload.voice_language,
        ):
            if ev.event == "routing":
                routing_info = ev.data
            elif ev.event == "done":
                done_payload = ev.data
            elif ev.event == "error":
                err_code = str(ev.data.get("code") or "CHAT_ERROR")
                status_map = {
                    "UNSUPPORTED_PROVIDER": 400,
                    "SARVAM_AUTH_ERROR": 401,
                    "POLLINATIONS_AUTH_ERROR": 401,
                    "SARVAM_INSUFFICIENT_CREDITS": 402,
                    "POLLINATIONS_INSUFFICIENT_CREDITS": 402,
                    "GROQ_RATE_LIMIT": 429,
                    "SARVAM_RATE_LIMIT": 429,
                    "POLLINATIONS_RATE_LIMIT": 429,
                    "GROQ_UPSTREAM_ERROR": 502,
                    "SARVAM_UPSTREAM_ERROR": 502,
                    "POLLINATIONS_UPSTREAM_ERROR": 502,
                    "POLLINATIONS_NOT_CONFIGURED": 503,
                }
                raise AuraError(
                    str(ev.data.get("message") or "Chat completion failed."),
                    code=err_code,
                    status_code=status_map.get(err_code, 503),
                )
    finally:
        await auth_repo.release_token_reservation(reservation_id)

    return ChatCompletionResponse(
        conversation_id=done_payload["conversation_id"],
        conversation_title=done_payload["conversation_title"],
        message=done_payload["message"],
        routing=routing_info,
        usage=done_payload.get("usage", {}),
    )


@router.post("/stream")
async def chat_stream(
    payload: ChatStreamRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    orchestrator: AuraOrchestrator = Depends(get_orchestrator),
    repo: AuraRepository = Depends(get_repo),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> StreamingResponse:
    """Stream tokens, agent routing events, and persisted metadata over Server-Sent Events."""
    est_tokens = max(200, estimate_tokens(payload.message) + 300)
    reservation_id = await auth_repo.reserve_user_tokens(
        current_user["id"],
        str(current_user.get("role") or "USER"),
        estimated_tokens=est_tokens,
        feature="research" if payload.research_mode else "chat",
    )
    if reservation_id is None:
        raise AuraError(
            "You have reached your token usage limit. Please wait for your quota to reset or contact an administrator.",
            code="TOKEN_QUOTA_EXCEEDED",
            status_code=429,
        )

    async def event_generator():
        reservation_released = False
        try:
            async for ev in orchestrator.handle_chat_stream(
                repo=repo,
                user_id=current_user["id"],
                conversation_id=payload.conversation_id,
                user_message=payload.message,
                requested_agent=payload.agent_id,
                requested_provider=payload.provider,
                requested_model=payload.model,
                requested_speed_mode=payload.speed_mode,
                document_ids=payload.document_ids,
                research_mode=payload.research_mode,
                voice_mode=payload.voice_mode,
                voice_language=payload.voice_language,
            ):
                if ev.event == "done":
                    await auth_repo.release_token_reservation(reservation_id)
                    reservation_released = True
                    acct_usage = await auth_repo.get_user_usage_summary(
                        current_user["id"],
                        str(current_user.get("role") or "USER"),
                    )
                    yield _format_sse("done", {**ev.data, "account_usage": acct_usage})
                else:
                    yield _format_sse(ev.event, ev.data)
        finally:
            if not reservation_released:
                await auth_repo.release_token_reservation(reservation_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
