"""Stage 7 Research API routes: live web search, deep research, webpage summarization, and saved reports."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse

from app.core.config import Settings
from app.core.exceptions import AuraError, sanitize_error_message
from app.db.auth_repository import AuthRepository
from app.db.repository import AuraRepository
from app.routers.deps import (
    get_app_settings,
    get_auth_repo,
    get_current_user,
    get_repo,
    get_research_orchestrator,
)
from app.schemas.memory import MemoryOut
from app.schemas.research import (
    ResearchReportOut,
    ResearchReportUpdate,
    ResearchRunRequest,
    ResearchStatusOut,
    SaveResearchMemoryRequest,
    SummarizeUrlRequest,
    SummarizeUrlResponse,
)
from app.services.memory_manager import contains_sensitive_info, retrieve_relevant_memories
from app.services.research_orchestrator import ResearchOrchestrator

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/research", tags=["research"])


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.get("/status", response_model=ResearchStatusOut)
async def get_research_status(
    settings: Settings = Depends(get_app_settings),
) -> ResearchStatusOut:
    return ResearchStatusOut(
        jina_configured=settings.is_jina_configured,
        tavily_configured=settings.is_jina_configured or settings.is_tavily_configured,
        provider="jina",
        web_fetch_enabled=True,
        max_search_results=settings.max_search_results,
        research_rate_limit_rpm=settings.research_rate_limit_rpm,
        modes=["web_search", "deep", "webpage", "comparison"],
    )


@router.post("/run")
async def run_research_stream(
    payload: ResearchRunRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    research_orchestrator: ResearchOrchestrator = Depends(get_research_orchestrator),
    repo: AuraRepository = Depends(get_repo),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> StreamingResponse:
    """Execute Stage 7 research and stream status steps, markdown tokens, citations, and report artifact."""
    query = (payload.query or "").strip()
    target_url = (payload.target_url or "").strip() or None
    if not query and not target_url:
        raise AuraError(
            "Please provide a research query or a webpage URL.",
            code="INVALID_RESEARCH_INPUT",
            status_code=400,
        )

    user_id = current_user["id"]
    quota_cfg = await auth_repo.get_quota_config()
    reservation_id = await auth_repo.reserve_user_tokens(
        user_id,
        str(current_user.get("role") or "USER"),
        estimated_tokens=int(quota_cfg["research_token_reserve"]),
        feature="research",
    )
    if reservation_id is None:
        raise AuraError(
            "You have reached your token usage limit. Please wait for your quota to reset or contact an administrator.",
            code="TOKEN_QUOTA_EXCEEDED",
            status_code=429,
        )
    effective_query = query or f"Summarize this website: {target_url}"
    preferences = await repo.get_preferences(user_id=user_id)
    memories: list[dict[str, Any]] = []
    if preferences.get("memory_enabled", True):
        active_memories = await repo.list_memories(user_id=user_id, active_only=True)
        memories = retrieve_relevant_memories(effective_query, active_memories, max_tokens=200, top_k=5)

    async def event_generator():
        try:
            async for ev in research_orchestrator.execute_research(
                repo=repo,
                user_id=user_id,
                query=effective_query,
                explicit_mode=payload.mode,
                target_url=target_url,
                conversation_id=payload.conversation_id,
                provider=payload.provider,
                model=payload.model,
                preferences=preferences,
                memories=memories,
                save_report=payload.save_report,
            ):
                if ev.event == "_internal_complete":
                    report = ev.data.get("research_report")
                    citations = list(ev.data.get("citations") or [])
                    sub_questions = list(ev.data.get("sub_questions") or [])
                    mode = str(ev.data.get("research_mode") or payload.mode)
                    p_tok = int(ev.data.get("prompt_tokens") or 0)
                    c_tok = int(ev.data.get("completion_tokens") or 0)
                    if p_tok + c_tok > 0:
                        try:
                            await auth_repo.log_ai_usage(
                                user_id=user_id,
                                conversation_id=payload.conversation_id,
                                agent_id="research",
                                provider=str(ev.data.get("provider") or "groq"),
                                model=str(ev.data.get("model") or ""),
                                feature="research",
                                success=True,
                                prompt_tokens=p_tok,
                                completion_tokens=c_tok,
                            )
                        except Exception:
                            pass
                    yield _format_sse(
                        "artifact",
                        {
                            "kind": "research_report",
                            "mode": mode,
                            "sub_questions": sub_questions,
                            "citations": citations,
                            "report": report,
                        },
                    )
                    yield _format_sse(
                        "done",
                        {
                            "mode": mode,
                            "sub_questions": sub_questions,
                            "citations": citations,
                            "report": report,
                            "full_text": str(ev.data.get("full_text") or ""),
                            "routing": {
                                "provider": ev.data.get("provider"),
                                "model": ev.data.get("model"),
                                "model_mode": ev.data.get("model_mode"),
                                "execution_strategy": ev.data.get("execution_strategy"),
                                "routing_reason": ev.data.get("routing_reason"),
                                "fallback_used": ev.data.get("fallback_used", False),
                            },
                            "usage": {
                                "prompt_tokens": p_tok,
                                "completion_tokens": c_tok,
                            },
                        },
                    )
                else:
                    yield _format_sse(ev.event, ev.data)
        except AuraError as exc:
            yield _format_sse(
                "error",
                {"code": exc.code, "message": sanitize_error_message(exc.message)},
            )
        except Exception as exc:
            logger.exception("Unhandled error during research stream")
            yield _format_sse(
                "error",
                {"code": "RESEARCH_STREAM_ERROR", "message": sanitize_error_message(str(exc))},
            )
        finally:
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


@router.post("/summarize-url", response_model=SummarizeUrlResponse)
async def summarize_webpage(
    payload: SummarizeUrlRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    research_orchestrator: ResearchOrchestrator = Depends(get_research_orchestrator),
    repo: AuraRepository = Depends(get_repo),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> SummarizeUrlResponse:
    """Safely fetch and summarize a public webpage (blocking local/private IPs and auth bypass)."""
    user_id = current_user["id"]
    quota_cfg = await auth_repo.get_quota_config()
    reservation_id = await auth_repo.reserve_user_tokens(
        user_id,
        str(current_user.get("role") or "USER"),
        estimated_tokens=int(quota_cfg["research_token_reserve"]),
        feature="research",
    )
    if reservation_id is None:
        raise AuraError(
            "You have reached your token usage limit. Please wait for your quota to reset or contact an administrator.",
            code="TOKEN_QUOTA_EXCEEDED",
            status_code=429,
        )
    question = (payload.question or "").strip()
    query = (
        f"Analyze {payload.url} and answer: {question}"
        if question
        else f"Summarize this website: {payload.url}"
    )
    preferences = await repo.get_preferences(user_id=user_id)

    full_text = ""
    citations: list[dict[str, Any]] = []
    report: dict[str, Any] | None = None

    try:
        async for ev in research_orchestrator.execute_research(
            repo=repo,
            user_id=user_id,
            query=query,
            explicit_mode="webpage",
            target_url=payload.url,
            conversation_id=payload.conversation_id,
            provider=payload.provider,
            model=payload.model,
            preferences=preferences,
            save_report=payload.save_report,
        ):
            if ev.event == "_internal_complete":
                full_text = str(ev.data.get("full_text") or "")
                citations = list(ev.data.get("citations") or [])
                report = ev.data.get("research_report")
                p_tok = int(ev.data.get("prompt_tokens") or 0)
                c_tok = int(ev.data.get("completion_tokens") or 0)
                if p_tok + c_tok > 0:
                    try:
                        await auth_repo.log_ai_usage(
                            user_id=user_id,
                            conversation_id=payload.conversation_id,
                            agent_id="research",
                            provider=str(ev.data.get("provider") or "groq"),
                            model=str(ev.data.get("model") or ""),
                            feature="research",
                            success=True,
                            prompt_tokens=p_tok,
                            completion_tokens=c_tok,
                        )
                    except Exception:
                        pass
    finally:
        await auth_repo.release_token_reservation(reservation_id)

    primary_source = citations[0] if citations else {}
    return SummarizeUrlResponse(
        url=str(primary_source.get("url") or payload.url),
        title=str((report or {}).get("title") or primary_source.get("title") or payload.url),
        summary=str((report or {}).get("summary") or primary_source.get("description") or ""),
        markdown=full_text,
        citations=citations,
        report=ResearchReportOut(**report) if report else None,
    )


@router.get("/history", response_model=list[ResearchReportOut])
async def list_research_history(
    search: str | None = Query(default=None, max_length=120),
    saved_only: bool = Query(default=False),
    limit: int = Query(default=40, ge=1, le=100),
    current_user: dict[str, Any] = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> list[ResearchReportOut]:
    rows = await repo.list_research_reports(
        user_id=current_user["id"],
        search=search,
        saved_only=saved_only,
        limit=limit,
    )
    return [ResearchReportOut(**r) for r in rows]


@router.get("/history/{report_id}", response_model=ResearchReportOut)
async def get_research_report(
    report_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> ResearchReportOut:
    row = await repo.get_research_report(report_id, user_id=current_user["id"])
    return ResearchReportOut(**row)


@router.patch("/history/{report_id}", response_model=ResearchReportOut)
async def update_research_report(
    report_id: str,
    payload: ResearchReportUpdate,
    current_user: dict[str, Any] = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> ResearchReportOut:
    row = await repo.update_research_report(
        report_id,
        user_id=current_user["id"],
        is_saved=payload.is_saved,
        title=payload.title,
    )
    return ResearchReportOut(**row)


@router.delete("/history/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_research_report(
    report_id: str,
    current_user: dict[str, Any] = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> Response:
    await repo.delete_research_report(report_id, user_id=current_user["id"])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/history/{report_id}/save-memory", response_model=MemoryOut, status_code=status.HTTP_201_CREATED)
async def save_research_to_memory(
    report_id: str,
    payload: SaveResearchMemoryRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> MemoryOut:
    report = await repo.get_research_report(report_id, user_id=current_user["id"])
    takeaway = (payload.note or "").strip() or str(report.get("summary") or report.get("query") or "")
    candidate = f"Research takeaway ({report['title']}): {takeaway}".strip()
    if len(candidate) > 560:
        candidate = f"{candidate[:557].rsplit(' ', 1)[0]}..."

    if contains_sensitive_info(candidate):
        raise AuraError(
            "Memories cannot store passwords, API keys, tokens, or sensitive personal secrets.",
            code="SENSITIVE_MEMORY_REJECTED",
            status_code=400,
        )

    memory = await repo.create_memory(
        user_id=current_user["id"],
        category=payload.category,
        content=candidate,
        source_conversation_id=report.get("conversation_id"),
        importance=payload.importance,
        is_active=True,
    )
    return MemoryOut(**memory)
