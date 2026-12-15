"""Unified Image Generation, Iterative Editing & Vision Manager for AURA AI."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.agents.base import AgentEvent
from app.core.config import Settings
from app.core.exceptions import AuraError, sanitize_error_message
from app.db.auth_repository import AuthRepository
from app.db.repository import AuraRepository
from app.services.pollinations_client import PollinationsClientService
from app.services.storage import StorageManager, build_storage_manager

_PROGRESS_STAGES: tuple[tuple[int, str], ...] = (
    (12, "Understanding your prompt."),
    (28, "Preparing image generation."),
    (48, "Creating your image."),
    (72, "Refining image details."),
    (88, "Creating your image."),
)


def derive_image_title(prompt: str) -> str:
    clean = " ".join((prompt or "").strip().split())
    if not clean:
        return "Generated Image"
    if len(clean) <= 44:
        return f"Image: {clean}"
    return f"Image: {clean[:41].rsplit(' ', 1)[0]}..."


class ImageGenerationManager:
    """Handles natural-language image generation, editing, SSE progress, and owner-isolated storage."""

    def __init__(
        self,
        *,
        settings: Settings,
        pollinations: PollinationsClientService,
        storage: StorageManager | None = None,
    ) -> None:
        self.settings = settings
        self.pollinations = pollinations
        self.storage = storage or build_storage_manager(settings)

    async def pick_best_model(
        self,
        *,
        prompt: str,
        requested_model: str | None = None,
        for_edit: bool = False,
    ) -> str:
        """Select the fastest healthy supported image model based on live catalog & task type."""
        if requested_model and requested_model.strip():
            return requested_model.strip()

        live_models = await self.pollinations.list_models(force_refresh=False)
        healthy = [m for m in live_models if m.get("available", True) and not m.get("paid_only", False)]
        ids = [m["id"] for m in healthy]

        if for_edit:
            edit_capable = [m["id"] for m in healthy if "image" in (m.get("input_modalities") or [])]
            for preferred in (
                self.settings.pollinations_edit_model,
                "black-forest-labs/flux.2-klein-4b",
                "black-forest-labs/flux.1-kontext-pro",
                "microsoft/mai-image-2.7-flash",
            ):
                if preferred in edit_capable:
                    return preferred
            if edit_capable:
                return edit_capable[0]
            return self.settings.pollinations_edit_model

        lower = (prompt or "").lower()
        wants_high_detail = any(
            w in lower for w in ("photorealistic", "hyperrealistic", "8k", "cinematic", "portrait", "detailed", "pro")
        )
        preferred_order = (
            (
                "black-forest-labs/flux.1.1-pro",
                "tongyi-mai/z-image-turbo",
                "black-forest-labs/flux.1-schnell",
            )
            if wants_high_detail
            else (
                self.settings.default_pollinations_model,
                "black-forest-labs/flux.1-schnell",
                "tongyi-mai/z-image-turbo",
                "black-forest-labs/flux.2-klein-4b",
            )
        )
        for cand in preferred_order:
            if cand in ids:
                return cand
        return ids[0] if ids else self.settings.default_pollinations_model

    async def find_attached_images(
        self,
        *,
        attached_docs: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Load all uploaded image attachments safely (up to 4) for multimodal vision requests."""
        found: list[dict[str, Any]] = []
        for doc in attached_docs or []:
            mime = str(doc.get("mime_type") or "").lower()
            if not mime.startswith("image/"):
                continue
            storage_path = str(doc.get("storage_path") or "")
            storage_provider = str(doc.get("storage_provider") or "local")
            raw_bytes = await self.storage.get_bytes(storage_path, storage_provider=storage_provider)
            if not raw_bytes:
                raise AuraError(
                    f"Attached image '{doc.get('filename') or 'image'}' could not be loaded from storage. Please re-attach it.",
                    code="IMAGE_FILE_MISSING",
                    status_code=404,
                )
            found.append(
                {
                    "id": doc["id"],
                    "source_type": "uploaded",
                    "bytes": raw_bytes,
                    "mime_type": mime,
                    "filename": doc.get("filename") or "image",
                    "prompt": doc.get("filename") or "uploaded image",
                    "url": f"/api/documents/{doc['id']}/file",
                }
            )
            if len(found) >= 4:
                break
        return found

    async def find_latest_image_context(
        self,
        *,
        repo: AuraRepository,
        user_id: str,
        conversation_id: str | None,
        history: list[dict[str, Any]] | None = None,
        attached_docs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Locate the most recent attached or generated image in the active conversation."""
        for doc in attached_docs or []:
            mime = str(doc.get("mime_type") or "").lower()
            if mime.startswith("image/"):
                raw_bytes = await self.storage.get_bytes(
                    str(doc.get("storage_path") or ""),
                    storage_provider=str(doc.get("storage_provider") or "local"),
                )
                if raw_bytes:
                    return {
                        "source_type": "uploaded",
                        "bytes": raw_bytes,
                        "mime_type": mime,
                        "prompt": doc.get("filename") or "uploaded image",
                    }

        if conversation_id and history:
            for msg in reversed(history):
                meta = msg.get("metadata") or {}
                gen = meta.get("generated_image") if isinstance(meta, dict) else None
                if isinstance(gen, dict) and gen.get("id"):
                    try:
                        rec = await repo.get_generated_image(str(gen["id"]), user_id=user_id)
                        img_bytes = await self.storage.get_bytes(
                            str(rec.get("storage_path") or ""),
                            storage_provider=str(rec.get("storage_provider") or "local"),
                        )
                        if img_bytes:
                            return {
                                "source_type": "generated",
                                "bytes": img_bytes,
                                "mime_type": str(rec.get("mime_type") or "image/jpeg"),
                                "prompt": str(rec.get("prompt") or ""),
                                "width": int(rec.get("width") or 1024),
                                "height": int(rec.get("height") or 1024),
                            }
                    except Exception:
                        continue
        return None

    async def generate_and_persist(
        self,
        *,
        repo: AuraRepository,
        auth_repo: AuthRepository,
        user_id: str,
        conversation_id: str | None,
        prompt: str,
        user_display_content: str,
        model: str | None = None,
        width: int = 1024,
        height: int = 1024,
        seed: int | None = None,
        source_image: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute generation or image modification with automatic model fallback and DB persistence."""
        clean_prompt = " ".join((prompt or "").strip().split())
        if not clean_prompt:
            raise AuraError("Please describe the image you want to create.", code="EMPTY_PROMPT", status_code=400)

        is_edit = source_image is not None and bool(source_image.get("bytes"))
        chosen_model = await self.pick_best_model(
            prompt=clean_prompt,
            requested_model=model,
            for_edit=is_edit,
        )

        if conversation_id:
            conv = await repo.get_conversation(conversation_id, user_id=user_id)
        else:
            conv = await repo.create_conversation(
                user_id=user_id,
                title=derive_image_title(clean_prompt),
                default_agent="conversational",
                model="aura-auto",
            )
            conversation_id = conv["id"]

        result: dict[str, Any]
        try:
            if is_edit and source_image is not None:
                try:
                    result = await self.pollinations.edit_image(
                        prompt=clean_prompt,
                        image_bytes=source_image["bytes"],
                        mime_type=source_image.get("mime_type", "image/png"),
                        model=chosen_model,
                        width=width,
                        height=height,
                    )
                except AuraError as edit_exc:
                    if edit_exc.code in ("POLLINATIONS_AUTH_ERROR", "POLLINATIONS_INSUFFICIENT_CREDITS"):
                        raise
                    # Automatic fallback: combine original subject + requested edit into a fresh generation
                    combined_prompt = (
                        f"{source_image['prompt']}, updated with: {clean_prompt}"
                        if source_image.get("prompt")
                        else clean_prompt
                    )
                    fallback_model = await self.pick_best_model(prompt=combined_prompt, for_edit=False)
                    result = await self.pollinations.generate_image(
                        prompt=combined_prompt,
                        model=fallback_model,
                        width=width,
                        height=height,
                        seed=seed,
                    )
            else:
                try:
                    result = await self.pollinations.generate_image(
                        prompt=clean_prompt,
                        model=chosen_model,
                        width=width,
                        height=height,
                        seed=seed,
                    )
                except AuraError as gen_exc:
                    if gen_exc.code in ("POLLINATIONS_AUTH_ERROR", "POLLINATIONS_INSUFFICIENT_CREDITS"):
                        raise
                    # Try one healthy alternate image model automatically before failing
                    alt = "tongyi-mai/z-image-turbo" if chosen_model != "tongyi-mai/z-image-turbo" else "black-forest-labs/flux.1-schnell"
                    result = await self.pollinations.generate_image(
                        prompt=clean_prompt,
                        model=alt,
                        width=width,
                        height=height,
                        seed=seed,
                    )
        except AuraError as exc:
            try:
                await auth_repo.log_ai_usage(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    agent_id="image",
                    provider="pollinations",
                    model=chosen_model,
                    feature="image_edit" if is_edit else "image",
                    success=False,
                    error_code=exc.code,
                )
            except Exception:
                pass
            raise

        raw_bytes = result.get("bytes") or b""
        if len(raw_bytes) < 64:
            raise AuraError(
                "Image provider returned an empty or invalid image payload.",
                code="INVALID_IMAGE_BYTES",
                status_code=502,
            )

        img_id = str(uuid.uuid4())
        object_key = f"generated_images/{user_id}/{img_id}.{result['ext']}"
        storage_provider, stored_path = await self.storage.put_bytes(
            object_key,
            raw_bytes,
            content_type=result["mime_type"],
        )

        try:
            saved_img = await repo.create_generated_image(
                image_id=img_id,
                user_id=user_id,
                conversation_id=conversation_id,
                prompt=clean_prompt,
                model=result["model"],
                mime_type=result["mime_type"],
                width=result["width"],
                height=result["height"],
                size_bytes=len(raw_bytes),
                storage_path=stored_path,
                storage_provider=storage_provider,
            )
        except Exception:
            await self.storage.delete_object(stored_path, storage_provider=storage_provider)
            raise

        user_meta: dict[str, Any] = {
            "type": "image_prompt",
            "width": result["width"],
            "height": result["height"],
        }
        if is_edit and source_image and source_image.get("source_type") == "uploaded" and source_image.get("url"):
            user_meta["attachments"] = [
                {
                    "id": source_image.get("id"),
                    "filename": source_image.get("filename") or "image",
                    "mime_type": source_image.get("mime_type") or "image/png",
                    "url": source_image.get("url"),
                }
            ]

        user_msg = await repo.add_message(
            user_id=user_id,
            conversation_id=conversation_id,
            role="user",
            content=user_display_content,
            metadata=user_meta,
        )

        image_meta = {
            "id": saved_img["id"],
            "conversation_id": conversation_id,
            "prompt": clean_prompt,
            "model": result["model"],
            "mime_type": result["mime_type"],
            "width": result["width"],
            "height": result["height"],
            "size_bytes": saved_img["size_bytes"],
            "url": f"/api/images/{saved_img['id']}",
            "download_url": f"/api/images/{saved_img['id']}?download=true",
            "latency_ms": result["latency_ms"],
        }

        caption = (
            f"Updated your image: *{clean_prompt}*"
            if is_edit
            else f"Here is your generated image for *{clean_prompt}*."
        )
        assistant_msg = await repo.add_message(
            user_id=user_id,
            conversation_id=conversation_id,
            role="assistant",
            content=caption,
            agent_id="conversational",
            model=result["model"],
            metadata={
                "type": "image_generation",
                "latency_ms": result["latency_ms"],
                "generated_image": image_meta,
            },
        )

        try:
            q_cfg = await auth_repo.get_quota_config()
            img_cost = int(q_cfg["image_token_cost"])
            await auth_repo.log_ai_usage(
                user_id=user_id,
                conversation_id=conversation_id,
                agent_id="image",
                provider="pollinations",
                model=result["model"],
                feature="image_edit" if is_edit else "image",
                success=True,
                latency_ms=result["latency_ms"],
                prompt_tokens=img_cost,
                completion_tokens=0,
            )
        except Exception:
            pass

        return {
            "conversation_id": conversation_id,
            "conversation_title": conv["title"],
            "user_message": user_msg,
            "message": assistant_msg,
            "image": image_meta,
        }

    async def stream_chat_image_generation(
        self,
        *,
        repo: AuraRepository,
        auth_repo: AuthRepository,
        user_id: str,
        conversation_id: str | None,
        prompt: str,
        raw_user_message: str,
        model: str | None = None,
        width: int = 1024,
        height: int = 1024,
        source_image: dict[str, Any] | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """Yield structured ChatGPT-style progress events while generating or editing an image."""
        if not self.pollinations.is_configured:
            yield AgentEvent(
                event="error",
                data={
                    "code": "POLLINATIONS_NOT_CONFIGURED",
                    "message": (
                        "Image generation is currently unavailable because no image-generation provider "
                        "(POLLINATIONS_API_KEY) is configured in backend/.env."
                    ),
                },
            )
            return

        started = time.perf_counter()
        if conversation_id:
            conv = await repo.get_conversation(conversation_id, user_id=user_id)
        else:
            conv = await repo.create_conversation(
                user_id=user_id,
                title=derive_image_title(prompt),
                default_agent="conversational",
                model="aura-auto",
            )
            conversation_id = conv["id"]

        yield AgentEvent(
            event="routing",
            data={
                "conversation_id": conversation_id,
                "conversation_title": conv["title"],
                "agent_id": "conversational",
                "agent_name": "AURA",
                "accent_color": "var(--accent-cyan)",
                "mode": "auto",
                "task_type": "image_edit" if source_image else "image_generation",
            },
        )

        yield AgentEvent(
            event="image_progress",
            data={
                "progress": 10,
                "estimated": True,
                "status": "Understanding your prompt.",
                "width": width,
                "height": height,
            },
        )

        task = asyncio.create_task(
            self.generate_and_persist(
                repo=repo,
                auth_repo=auth_repo,
                user_id=user_id,
                conversation_id=conversation_id,
                prompt=prompt,
                user_display_content=raw_user_message.strip(),
                model=model,
                width=width,
                height=height,
                source_image=source_image,
            )
        )

        yield AgentEvent(
            event="image_progress",
            data={
                "progress": 24,
                "estimated": True,
                "status": "Preparing image generation.",
                "width": width,
                "height": height,
            },
        )

        progress_steps = [
            (40, "Creating your image."),
            (58, "Creating your image."),
            (74, "Refining image details."),
            (86, "Refining image details."),
            (92, "Refining image details."),
        ]
        step_idx = 0

        try:
            while not task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=1.35)
                except asyncio.TimeoutError:
                    if step_idx < len(progress_steps):
                        pct, label = progress_steps[step_idx]
                        step_idx += 1
                    else:
                        pct, label = 92, "Refining image details."
                    yield AgentEvent(
                        event="image_progress",
                        data={
                            "progress": pct,
                            "estimated": True,
                            "status": label,
                            "width": width,
                            "height": height,
                        },
                    )

            payload = await task

            # Real post-generation stage before showing 100% completed image
            yield AgentEvent(
                event="image_progress",
                data={
                    "progress": 96,
                    "estimated": False,
                    "status": "Finalizing your image.",
                    "width": payload["image"]["width"],
                    "height": payload["image"]["height"],
                },
            )
            yield AgentEvent(
                event="image_progress",
                data={
                    "progress": 100,
                    "estimated": False,
                    "status": "Finalizing your image.",
                    "width": payload["image"]["width"],
                    "height": payload["image"]["height"],
                },
            )

            latency_ms = int((time.perf_counter() - started) * 1000)
            yield AgentEvent(
                event="done",
                data={
                    "conversation_id": payload["conversation_id"],
                    "conversation_title": payload["conversation_title"],
                    "message": payload["message"],
                    "routing": {
                        "model_mode": "auto",
                        "execution_strategy": "unified_image",
                        "task_type": "image_edit" if source_image else "image_generation",
                    },
                    "usage": {"latency_ms": latency_ms},
                },
            )
        except asyncio.CancelledError:
            if not task.done():
                task.cancel()
            raise
        except AuraError as exc:
            msg = exc.message
            if exc.code not in ("POLLINATIONS_NOT_CONFIGURED", "POLLINATIONS_AUTH_ERROR", "POLLINATIONS_INSUFFICIENT_CREDITS"):
                msg = f"Image generation is currently unavailable: {msg}"
            yield AgentEvent(event="error", data={"code": exc.code, "message": msg})
        except Exception as exc:
            yield AgentEvent(
                event="error",
                data={
                    "code": "POLLINATIONS_UPSTREAM_ERROR",
                    "message": f"Image generation is currently unavailable: {sanitize_error_message(str(exc))}",
                },
            )
