"""Personal productivity tasks, reminders, and notes endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response, status

from app.db.repository import AuraRepository
from app.routers.deps import get_current_user, get_repo
from app.schemas.productivity import (
    ProductivityItemCreate,
    ProductivityItemOut,
    ProductivityItemUpdate,
)

router = APIRouter(prefix="/api/productivity/items", tags=["productivity"])


@router.get("", response_model=list[ProductivityItemOut])
async def list_items(
    status_filter: str | None = Query(default=None, alias="status"),
    kind: str | None = Query(default=None),
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> list[ProductivityItemOut]:
    rows = await repo.list_productivity_items(user_id=current_user["id"], status=status_filter, kind=kind)
    return [ProductivityItemOut(**r) for r in rows]


@router.post("", response_model=ProductivityItemOut, status_code=status.HTTP_201_CREATED)
async def create_item(
    payload: ProductivityItemCreate,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> ProductivityItemOut:
    row = await repo.create_productivity_item(
        user_id=current_user["id"],
        title=payload.title,
        kind=payload.kind,
        details=payload.details,
        status=payload.status,
        priority=payload.priority,
        due_at=payload.due_at,
        conversation_id=payload.conversation_id,
    )
    return ProductivityItemOut(**row)


@router.patch("/{item_id}", response_model=ProductivityItemOut)
async def update_item(
    item_id: str,
    payload: ProductivityItemUpdate,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> ProductivityItemOut:
    row = await repo.update_productivity_item(
        item_id,
        user_id=current_user["id"],
        title=payload.title,
        details=payload.details,
        status=payload.status,
        priority=payload.priority,
        due_at=payload.due_at,
    )
    return ProductivityItemOut(**row)


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_item(
    item_id: str,
    current_user: dict = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
) -> Response:
    await repo.delete_productivity_item(item_id, user_id=current_user["id"])
    return Response(status_code=status.HTTP_204_NO_CONTENT)
