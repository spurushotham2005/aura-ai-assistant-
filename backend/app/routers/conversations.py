"""Conversation CRUD and message history endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status

from app.core.config import Settings
from app.db.repository import AuraRepository
from app.routers.deps import get_app_settings, get_current_user, get_repo
from app.schemas.conversation import (
    ConversationCreate,
    ConversationDetailOut,
    ConversationOut,
    ConversationUpdate,
    MessageOut,
)

router = APIRouter(prefix="/api/conversations", tags=["conversations"])


@router.get("", response_model=list[ConversationOut])
async def list_conversations(
    search: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> list[ConversationOut]:
    rows = await repo.list_conversations(user_id=current_user["id"], search=search, limit=limit)
    return [ConversationOut(**r) for r in rows]


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    payload: ConversationCreate,
    current_user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
    repo: AuraRepository = Depends(get_repo),
) -> ConversationOut:
    row = await repo.create_conversation(
        user_id=current_user["id"],
        title=payload.title,
        default_agent=payload.default_agent,
        model=payload.model or settings.default_groq_model,
    )
    return ConversationOut(**row)


@router.get("/{conversation_id}", response_model=ConversationDetailOut)
async def get_conversation(
    conversation_id: str,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> ConversationDetailOut:
    conv = await repo.get_conversation(conversation_id, user_id=current_user["id"])
    messages = await repo.list_messages(conversation_id, user_id=current_user["id"])
    return ConversationDetailOut(
        conversation=ConversationOut(**conv),
        messages=[MessageOut(**m) for m in messages],
    )


@router.get("/{conversation_id}/messages", response_model=list[MessageOut])
async def list_messages(
    conversation_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> list[MessageOut]:
    messages = await repo.list_messages(conversation_id, user_id=current_user["id"], limit=limit)
    return [MessageOut(**m) for m in messages]


@router.patch("/{conversation_id}", response_model=ConversationOut)
async def update_conversation(
    conversation_id: str,
    payload: ConversationUpdate,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> ConversationOut:
    row = await repo.update_conversation(
        conversation_id,
        user_id=current_user["id"],
        title=payload.title,
        default_agent=payload.default_agent,
        model=payload.model,
        is_pinned=payload.is_pinned,
    )
    return ConversationOut(**row)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_conversation(
    conversation_id: str,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> Response:
    await repo.delete_conversation(conversation_id, user_id=current_user["id"])
    return Response(status_code=status.HTTP_204_NO_CONTENT)
