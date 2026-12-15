"""Authenticated Pollinations AI image generation, user-scoped serving, and safe download endpoints."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, Response

from app.core.config import Settings
from app.core.exceptions import AuraError, ResourceNotFoundError
from app.db.auth_repository import AuthRepository
from app.db.repository import AuraRepository
from app.routers.deps import (
    get_app_settings,
    get_auth_repo,
    get_current_user,
    get_image_manager,
    get_pollinations_service,
    get_repo,
    get_storage_manager,
)
from app.services.storage import StorageManager
from app.schemas.image import (
    GeneratedImageMeta,
    ImageGenerateRequest,
    ImageGenerateResponse,
    ImageModelInfo,
    ImageModelsCatalogResponse,
)
from app.services.image_manager import ImageGenerationManager
from app.services.pollinations_client import (
    CURATED_POLLINATIONS_IMAGE_MODELS,
    PollinationsClientService,
)

router = APIRouter(prefix="/api/images", tags=["images"])


@router.get("/models", response_model=ImageModelsCatalogResponse)
async def list_image_models(
    refresh: bool = False,
    settings: Settings = Depends(get_app_settings),
    pollinations: PollinationsClientService = Depends(get_pollinations_service),
) -> ImageModelsCatalogResponse:
    """Return available Pollinations image models without exposing API credentials."""
    models = await pollinations.list_models(force_refresh=refresh)
    err = pollinations.last_live_error
    if not pollinations.is_configured:
        status = "not_configured"
        display_models = [
            {**dict(item), "available": False, "configured": False}
            for item in CURATED_POLLINATIONS_IMAGE_MODELS
        ]
    elif err and not models:
        status = "error"
        display_models = [
            {**dict(item), "available": False, "configured": True}
            for item in CURATED_POLLINATIONS_IMAGE_MODELS
        ]
    else:
        status = "ready"
        display_models = models

    return ImageModelsCatalogResponse(
        configured=pollinations.is_configured,
        status=status,
        default_model=settings.default_pollinations_model,
        error=err if status == "error" else None,
        models=[ImageModelInfo(**m) for m in display_models],
    )


@router.post("/generate", response_model=ImageGenerateResponse)
async def generate_image(
    payload: ImageGenerateRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    image_manager: ImageGenerationManager = Depends(get_image_manager),
    repo: AuraRepository = Depends(get_repo),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> ImageGenerateResponse:
    """Generate an image via centralized ImageGenerationManager and persist in conversation history."""
    quota_cfg = await auth_repo.get_quota_config()
    reservation_id = await auth_repo.reserve_user_tokens(
        current_user["id"],
        str(current_user.get("role") or "USER"),
        estimated_tokens=int(quota_cfg["image_token_cost"]),
        feature="image",
    )
    if reservation_id is None:
        raise AuraError(
            "You have reached your token usage limit. Image generation is paused until your quota resets.",
            code="TOKEN_QUOTA_EXCEEDED",
            status_code=429,
        )
    clean_prompt = payload.prompt.strip()
    try:
        data = await image_manager.generate_and_persist(
            repo=repo,
            auth_repo=auth_repo,
            user_id=current_user["id"],
            conversation_id=payload.conversation_id,
            prompt=clean_prompt,
            user_display_content=f"Generate image: {clean_prompt}",
            model=payload.model,
            width=payload.width,
            height=payload.height,
            seed=payload.seed,
        )
    finally:
        await auth_repo.release_token_reservation(reservation_id)
    return ImageGenerateResponse(
        conversation_id=data["conversation_id"],
        conversation_title=data["conversation_title"],
        user_message=data["user_message"],
        message=data["message"],
        image=GeneratedImageMeta(**data["image"]),
    )


@router.get("/{image_id}")
async def fetch_generated_image(
    image_id: str,
    download: bool = Query(default=False),
    current_user: dict[str, Any] = Depends(get_current_user),
    repo: AuraRepository = Depends(get_repo),
    storage: StorageManager = Depends(get_storage_manager),
) -> Response:
    """Serve or download a user's generated image with strict owner isolation and persistent storage support."""
    record = await repo.get_generated_image(image_id, user_id=current_user["id"])
    storage_provider = str(record.get("storage_provider") or "local")
    storage_path = str(record.get("storage_path") or "")

    data = await storage.get_bytes(storage_path, storage_provider=storage_provider)
    if not data:
        raise AuraError(
            "This generated image is no longer available or has expired from storage.",
            code="IMAGE_EXPIRED",
            status_code=404,
        )

    mime = str(record.get("mime_type") or "image/png")
    ext = "png" if mime == "image/png" else "webp" if mime == "image/webp" else "jpg"
    headers = {"Cache-Control": "private, max-age=86400"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="aura-image-{image_id[:8]}.{ext}"'
    return Response(content=data, media_type=mime, headers=headers)
