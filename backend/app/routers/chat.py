"""Chat completion endpoints (both JSON REST and SSE streaming)."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agents.orchestrator import AuraOrchestrator
from app.core.exceptions import AuraError
from app.db.repository import AuraRepository
from app.routers.deps import get_current_user, get_orchestrator, get_repo
from app.schemas.chat import ChatStreamRequest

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
) -> ChatCompletionResponse:
    """Synchronous JSON chat completion wrapper returning the persisted turn and routing info."""
    routing_info: dict[str, Any] = {}
    done_payload: dict[str, Any] = {}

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
) -> StreamingResponse:
    """Stream tokens, agent routing events, and persisted metadata over Server-Sent Events."""

    async def event_generator():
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
            yield _format_sse(ev.event, ev.data)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
