"""Long-term AI memory and user personalization endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status

from app.core.exceptions import AuraError
from app.db.repository import AuraRepository
from app.routers.deps import get_current_user, get_repo
from app.schemas.memory import (
    MemoryCategory,
    MemoryCreate,
    MemoryOut,
    MemoryUpdate,
    UserPreferencesOut,
    UserPreferencesUpdate,
)
from app.services.memory_manager import contains_sensitive_info

router = APIRouter(prefix="/api", tags=["memory & personalization"])


@router.get("/memories", response_model=list[MemoryOut])
async def list_memories(
    category: MemoryCategory | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    active_only: bool = Query(default=False),
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> list[MemoryOut]:
    rows = await repo.list_memories(
        user_id=current_user["id"],
        category=category,
        search=search,
        active_only=active_only,
    )
    return [MemoryOut(**r) for r in rows]


@router.post("/memories", response_model=MemoryOut, status_code=status.HTTP_201_CREATED)
async def create_memory(
    payload: MemoryCreate,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> MemoryOut:
    if contains_sensitive_info(payload.content):
        raise AuraError(
            "Memories cannot store passwords, API keys, tokens, or sensitive personal secrets.",
            code="SENSITIVE_MEMORY_REJECTED",
            status_code=400,
        )
    row = await repo.create_memory(
        user_id=current_user["id"],
        category=payload.category,
        content=payload.content,
        importance=payload.importance,
        is_active=payload.is_active,
    )
    return MemoryOut(**row)


@router.patch("/memories/{memory_id}", response_model=MemoryOut)
async def update_memory(
    memory_id: str,
    payload: MemoryUpdate,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> MemoryOut:
    if payload.content and contains_sensitive_info(payload.content):
        raise AuraError(
            "Memories cannot store passwords, API keys, tokens, or sensitive personal secrets.",
            code="SENSITIVE_MEMORY_REJECTED",
            status_code=400,
        )
    row = await repo.update_memory(
        memory_id,
        user_id=current_user["id"],
        category=payload.category,
        content=payload.content,
        importance=payload.importance,
        is_active=payload.is_active,
    )
    return MemoryOut(**row)


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_memory(
    memory_id: str,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> Response:
    await repo.delete_memory(memory_id, user_id=current_user["id"])
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/memories")
async def clear_memories(
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> dict[str, int]:
    deleted = await repo.clear_memories(user_id=current_user["id"])
    return {"deleted_count": deleted}


@router.get("/preferences", response_model=UserPreferencesOut)
async def get_preferences(
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> UserPreferencesOut:
    prefs = await repo.get_preferences(user_id=current_user["id"])
    return UserPreferencesOut(**prefs)


@router.put("/preferences", response_model=UserPreferencesOut)
async def update_preferences(
    payload: UserPreferencesUpdate,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> UserPreferencesOut:
    if payload.custom_instructions and contains_sensitive_info(payload.custom_instructions):
        raise AuraError(
            "Custom instructions cannot contain API keys, passwords, or secrets.",
            code="SENSITIVE_PREFERENCE_REJECTED",
            status_code=400,
        )
    prefs = await repo.update_preferences(
        user_id=current_user["id"],
        memory_enabled=payload.memory_enabled,
        response_style=payload.response_style,
        preferred_language=payload.preferred_language,
        programming_languages=payload.programming_languages,
        ongoing_projects=payload.ongoing_projects,
        explanation_level=payload.explanation_level,
        custom_instructions=payload.custom_instructions,
    )
    return UserPreferencesOut(**prefs)
