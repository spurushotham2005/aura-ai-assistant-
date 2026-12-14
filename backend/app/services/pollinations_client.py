"""Async Pollinations AI image-generation client (https://gen.pollinations.ai)."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

import httpx
from PIL import Image

from app.core.config import Settings
from app.core.exceptions import (
    PollinationsNotConfiguredError,
    PollinationsRateLimitError,
    PollinationsUpstreamError,
    sanitize_error_message,
)
from app.services.groq_client import StreamToken
from app.services.token_manager import compact_messages, compute_token_budget

logger = logging.getLogger("aura.pollinations")

POLLINATIONS_IMAGE_MODELS_ENDPOINT = "https://gen.pollinations.ai/image/models"
POLLINATIONS_TEXT_MODELS_ENDPOINT = "https://gen.pollinations.ai/text/models"
POLLINATIONS_IMAGE_BASE = "https://gen.pollinations.ai/image"
POLLINATIONS_IMAGE_EDITS_ENDPOINT = "https://gen.pollinations.ai/v1/images/edits"
POLLINATIONS_CHAT_ENDPOINT = "https://gen.pollinations.ai/v1/chat/completions"

MAX_RETRIES = 2

CURATED_POLLINATIONS_CHAT_MODELS: list[dict[str, Any]] = [
    {
        "id": "openai/gpt-5.4-nano",
        "label": "GPT-5.4 Nano (Vision)",
        "owned_by": "OpenAI",
        "provider": "pollinations",
        "tier": "fast",
        "capabilities": ["fast", "general", "vision", "ocr"],
        "input_modalities": ["text", "image"],
        "latency_profile": "ultra-fast",
        "description": "Fast multimodal chat & vision model supporting OCR and screenshot understanding.",
        "available": True,
        "configured": True,
    },
    {
        "id": "openai/gpt-6.2-sol",
        "label": "GPT-6.2 Sol (Vision)",
        "owned_by": "OpenAI",
        "provider": "pollinations",
        "tier": "reasoning",
        "capabilities": ["reasoning", "coding", "vision"],
        "input_modalities": ["text", "image"],
        "latency_profile": "balanced",
        "description": "High-capability coding, reasoning, and multimodal image understanding model.",
        "available": True,
        "configured": True,
    },
    {
        "id": "mistralai/mistral-large-4",
        "label": "Mistral Large 4 (Vision)",
        "owned_by": "Mistral AI",
        "provider": "pollinations",
        "tier": "reasoning",
        "capabilities": ["reasoning", "coding", "multilingual", "vision"],
        "input_modalities": ["text", "image"],
        "latency_profile": "balanced",
        "description": "Multilingual & multimodal model for images, code, and long documents.",
        "available": True,
        "configured": True,
    },
]

CURATED_POLLINATIONS_IMAGE_MODELS: list[dict[str, Any]] = [
    {
        "id": "black-forest-labs/flux.1-schnell",
        "label": "FLUX.1 Schnell",
        "publisher": "Black Forest Labs",
        "aliases": ["flux"],
        "description": "Fast high-quality photorealistic and illustrative image generation.",
        "paid_only": False,
        "available": True,
        "configured": True,
        "provider": "pollinations",
    },
    {
        "id": "tongyi-mai/z-image-turbo",
        "label": "Z-Image Turbo",
        "publisher": "Alibaba",
        "aliases": ["z-image", "zimage"],
        "description": "Quickly generate sharp images with built-in upscaling.",
        "paid_only": False,
        "available": True,
        "configured": True,
        "provider": "pollinations",
    },
    {
        "id": "black-forest-labs/flux.2-klein-4b",
        "label": "FLUX.2 Klein 4B",
        "publisher": "Black Forest Labs",
        "aliases": ["flux-klein", "klein"],
        "description": "Compact fast FLUX.2 generation model.",
        "paid_only": False,
        "available": True,
        "configured": True,
        "provider": "pollinations",
    },
]

_MIME_TO_EXT = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


def _extract_pollinations_error(response: httpx.Response) -> str:
    msg = f"HTTP {response.status_code}"
    try:
        payload = response.json()
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict) and err.get("message"):
                msg = str(err["message"])
            elif payload.get("message"):
                msg = str(payload["message"])
            elif payload.get("detail"):
                msg = str(payload["detail"])
    except Exception:
        if response.text:
            msg = response.text[:240]
    return sanitize_error_message(msg)


def _detect_image_mime(raw_bytes: bytes, header_ct: str) -> tuple[str, str] | None:
    clean_ct = (header_ct or "").split(";", 1)[0].strip().lower()
    if clean_ct in _MIME_TO_EXT:
        return clean_ct, _MIME_TO_EXT[clean_ct]
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp", "webp"
    if clean_ct.startswith("image/"):
        ext = clean_ct.split("/", 1)[1].split("+", 1)[0] or "png"
        return clean_ct, ext
    return None


class PollinationsClientService:
    """Async authenticated client for Pollinations AI image model catalog & generation."""

    provider_id = "pollinations"

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._http: httpx.AsyncClient | None = None
        self._cached_models: list[dict[str, Any]] | None = None
        self._models_cached_at: float = 0.0
        self._cached_text_models: list[dict[str, Any]] | None = None
        self._text_models_cached_at: float = 0.0
        self._last_live_error: str | None = None

    @property
    def is_configured(self) -> bool:
        return self._settings.is_pollinations_configured

    @property
    def last_live_error(self) -> str | None:
        return self._last_live_error

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            timeout = httpx.Timeout(self._settings.pollinations_timeout_seconds)
            limits = httpx.Limits(max_keepalive_connections=8, max_connections=16)
            self._http = httpx.AsyncClient(
                timeout=timeout,
                limits=limits,
                transport=self._transport,
                follow_redirects=True,
            )
        return self._http

    async def close(self) -> None:
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()
        self._http = None

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._settings.pollinations_api_key}"}

    def _raise_for_http_error(self, response: httpx.Response, *, context_label: str) -> None:
        detail = _extract_pollinations_error(response)
        self._last_live_error = detail
        if response.status_code in (401, 403):
            raise PollinationsUpstreamError(
                f"Pollinations rejected POLLINATIONS_API_KEY ({detail}). Verify POLLINATIONS_API_KEY in backend .env.",
                status_code=response.status_code,
                code="POLLINATIONS_AUTH_ERROR",
            )
        if response.status_code == 402:
            raise PollinationsUpstreamError(
                f"Pollinations account has insufficient pollen credits ({detail}). Top up credits at enter.pollinations.ai.",
                status_code=402,
                code="POLLINATIONS_INSUFFICIENT_CREDITS",
            )
        if response.status_code == 429:
            raise PollinationsRateLimitError(
                f"Pollinations AI rate limit reached ({detail}). Please wait briefly and try again."
            )
        raise PollinationsUpstreamError(
            f"Pollinations {context_label} failed ({detail}).",
            status_code=502 if response.status_code >= 500 else response.status_code,
        )

    async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Discover live Pollinations image models from https://gen.pollinations.ai/image/models."""
        if not self.is_configured:
            self._last_live_error = None
            return []

        now = time.monotonic()
        if not force_refresh and self._cached_models is not None and (now - self._models_cached_at) < 300:
            return [dict(m) for m in self._cached_models]

        try:
            resp = await self._get_http_client().get(
                POLLINATIONS_IMAGE_MODELS_ENDPOINT,
                headers=self._auth_headers(),
            )
            if resp.status_code in (401, 403):
                self._last_live_error = "Invalid Pollinations API key."
                return []
            if resp.status_code >= 400:
                self._last_live_error = _extract_pollinations_error(resp)
                if self._cached_models:
                    return [dict(m) for m in self._cached_models]
                return [dict(m) for m in CURATED_POLLINATIONS_IMAGE_MODELS]

            raw_list = resp.json()
            models: list[dict[str, Any]] = []
            for item in raw_list if isinstance(raw_list, list) else []:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                outputs = item.get("output_modalities") or ["image"]
                if "image" not in outputs:
                    continue
                inputs = list(item.get("input_modalities") or ["text"])
                health_obj = item.get("health") if isinstance(item.get("health"), dict) else {}
                health_status = str(health_obj.get("status") or "healthy").lower()
                is_healthy = health_status in ("healthy", "ok", "ready", "")
                models.append(
                    {
                        "id": name,
                        "label": str(item.get("title") or name.split("/")[-1]),
                        "publisher": str(item.get("publisher") or "Pollinations"),
                        "aliases": list(item.get("aliases") or []),
                        "description": str(item.get("description") or "Pollinations AI image generation model."),
                        "input_modalities": inputs,
                        "paid_only": bool(item.get("paid_only", False)),
                        "available": is_healthy,
                        "configured": True,
                        "provider": "pollinations",
                    }
                )
            if models:
                models.sort(
                    key=lambda m: (
                        0 if m["id"] == self._settings.default_pollinations_model else 1,
                        1 if m["paid_only"] else 0,
                        m["label"],
                    )
                )
                self._cached_models = models
                self._models_cached_at = now
                self._last_live_error = None
                return [dict(m) for m in models]
            return [dict(m) for m in CURATED_POLLINATIONS_IMAGE_MODELS]
        except Exception as exc:
            self._last_live_error = sanitize_error_message(str(exc)) or "Failed to fetch Pollinations image models."
            if self._cached_models:
                return [dict(m) for m in self._cached_models]
            return [dict(m) for m in CURATED_POLLINATIONS_IMAGE_MODELS]

    async def generate_image(
        self,
        *,
        prompt: str,
        model: str | None = None,
        width: int = 1024,
        height: int = 1024,
        seed: int | None = None,
    ) -> dict[str, Any]:
        """Generate an image via https://gen.pollinations.ai/image/{prompt} using Bearer auth."""
        if not self.is_configured:
            raise PollinationsNotConfiguredError()

        clean_prompt = " ".join((prompt or "").strip().split())
        if not clean_prompt:
            raise PollinationsUpstreamError(
                "Please enter a descriptive prompt to generate an image.",
                status_code=400,
                code="POLLINATIONS_EMPTY_PROMPT",
            )
        clean_prompt = clean_prompt[:1500]
        target_model = (model or self._settings.default_pollinations_model or "black-forest-labs/flux.1-schnell").strip()
        w = max(256, min(1536, int(width)))
        h = max(256, min(1536, int(height)))

        encoded_prompt = quote(clean_prompt, safe="")
        url = f"{POLLINATIONS_IMAGE_BASE}/{encoded_prompt}"
        params: dict[str, Any] = {
            "model": target_model,
            "width": w,
            "height": h,
            "nologo": "true",
        }
        if seed is not None:
            params["seed"] = int(seed)

        started = time.perf_counter()
        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = await self._get_http_client().get(
                    url,
                    params=params,
                    headers=self._auth_headers(),
                )
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                    await asyncio.sleep(0.9 * (2 ** attempt))
                    continue
                if resp.status_code >= 400:
                    self._raise_for_http_error(resp, context_label="image generation")

                detected = _detect_image_mime(resp.content, resp.headers.get("content-type", ""))
                if not detected or len(resp.content) < 64:
                    raise PollinationsUpstreamError(
                        "Pollinations returned an unexpected non-image response.",
                        status_code=502,
                    )
                mime_type, ext = detected
                self._last_live_error = None
                return {
                    "bytes": resp.content,
                    "mime_type": mime_type,
                    "ext": ext,
                    "model": target_model,
                    "width": w,
                    "height": h,
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                }
            except PollinationsUpstreamError:
                raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(0.9 * (2 ** attempt))
                    continue
                raise PollinationsUpstreamError(
                    (
                        "Image generation timed out. Please retry shortly."
                        if isinstance(exc, httpx.TimeoutException)
                        else f"Image service connection failed: {sanitize_error_message(str(exc))}"
                    ),
                    status_code=504 if isinstance(exc, httpx.TimeoutException) else 502,
                ) from exc

        raise PollinationsRateLimitError("Pollinations AI rate limit persisted after retries.")

    async def edit_image(
        self,
        *,
        prompt: str,
        image_bytes: bytes,
        mime_type: str = "image/png",
        model: str | None = None,
        width: int = 1024,
        height: int = 1024,
    ) -> dict[str, Any]:
        """Edit or transform an existing image using Pollinations image-to-image endpoint."""
        if not self.is_configured:
            raise PollinationsNotConfiguredError()
        clean_prompt = " ".join((prompt or "").strip().split())
        if not clean_prompt:
            raise PollinationsUpstreamError(
                "Please describe the changes you want to make to the image.",
                status_code=400,
                code="POLLINATIONS_EMPTY_PROMPT",
            )

        target_model = (model or self._settings.pollinations_edit_model or "black-forest-labs/flux.2-klein-4b").strip()
        w = max(256, min(1536, int(width)))
        h = max(256, min(1536, int(height)))
        ext = _MIME_TO_EXT.get((mime_type or "").lower(), "png")
        started = time.perf_counter()

        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = await self._get_http_client().post(
                    POLLINATIONS_IMAGE_EDITS_ENDPOINT,
                    headers=self._auth_headers(),
                    data={
                        "prompt": clean_prompt[:1500],
                        "model": target_model,
                        "size": f"{w}x{h}",
                    },
                    files={"image": (f"source.{ext}", image_bytes, mime_type or "image/png")},
                )
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                    await asyncio.sleep(0.9 * (2 ** attempt))
                    continue
                if resp.status_code >= 400:
                    self._raise_for_http_error(resp, context_label="image editing")

                ct = (resp.headers.get("content-type") or "").lower()
                raw_out: bytes = b""
                out_ct = ct
                if "application/json" in ct:
                    payload = resp.json()
                    items = payload.get("data") if isinstance(payload, dict) else []
                    first = items[0] if items else {}
                    b64 = (first or {}).get("b64_json") or ""
                    if b64:
                        raw_out = base64.b64decode(b64)
                        out_ct = ""
                    elif (first or {}).get("url"):
                        fetch = await self._get_http_client().get(str(first["url"]))
                        raw_out = fetch.content
                        out_ct = fetch.headers.get("content-type", "")
                else:
                    raw_out = resp.content

                detected = _detect_image_mime(raw_out, out_ct)
                if not detected or len(raw_out) < 64:
                    raise PollinationsUpstreamError(
                        "Image editor returned an unexpected non-image response.",
                        status_code=502,
                    )
                out_mime, out_ext = detected
                self._last_live_error = None
                return {
                    "bytes": raw_out,
                    "mime_type": out_mime,
                    "ext": out_ext,
                    "model": target_model,
                    "width": w,
                    "height": h,
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                }
            except PollinationsUpstreamError:
                raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(0.9 * (2 ** attempt))
                    continue
                raise PollinationsUpstreamError(
                    f"Image editing request failed: {sanitize_error_message(str(exc))}",
                    status_code=504 if isinstance(exc, httpx.TimeoutException) else 502,
                ) from exc

        raise PollinationsRateLimitError("Pollinations AI rate limit persisted after retries.")

    async def list_text_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Discover live Pollinations text & multimodal chat models (strictly excluding DeepSeek)."""
        if not self.is_configured:
            return []

        now = time.monotonic()
        if not force_refresh and self._cached_text_models is not None and (now - self._text_models_cached_at) < 300:
            return [dict(m) for m in self._cached_text_models]

        try:
            resp = await self._get_http_client().get(
                POLLINATIONS_TEXT_MODELS_ENDPOINT,
                headers=self._auth_headers(),
            )
            if resp.status_code in (401, 403):
                self._last_live_error = "Invalid Pollinations API key."
                return []
            if resp.status_code >= 400:
                self._last_live_error = _extract_pollinations_error(resp)
                if self._cached_text_models:
                    return [dict(m) for m in self._cached_text_models]
                return [dict(m) for m in CURATED_POLLINATIONS_CHAT_MODELS]

            raw_list = resp.json()
            models: list[dict[str, Any]] = []
            for item in raw_list if isinstance(raw_list, list) else []:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or item.get("id") or "").strip()
                if not name or "deepseek" in name.lower() or name.lower().startswith("community/"):
                    continue
                aliases = [str(a) for a in (item.get("aliases") or [])]
                if any("deepseek" in a.lower() for a in aliases):
                    continue
                if bool(item.get("paid_only", False)):
                    continue
                inputs = [str(x).lower() for x in (item.get("input_modalities") or ["text"])]
                outputs = [str(x).lower() for x in (item.get("output_modalities") or ["text"])]
                if "text" not in outputs:
                    continue
                has_vision = "image" in inputs
                health_obj = item.get("health") if isinstance(item.get("health"), dict) else {}
                health_status = str(health_obj.get("status") or "healthy").lower()
                is_healthy = health_status in ("healthy", "ok", "ready", "")
                desc = str(item.get("description") or "Pollinations AI conversational and reasoning model.")
                lower_id = name.lower()
                is_fast = any(tok in lower_id for tok in ("nano", "mini", "flash", "turbo", "luna"))
                caps = ["general"]
                if "coding" in desc.lower() or "code" in desc.lower() or "codex" in lower_id or "sol" in lower_id:
                    caps.append("coding")
                if "reason" in desc.lower() or not is_fast:
                    caps.append("reasoning")
                if has_vision:
                    caps.extend(["vision", "ocr"])
                if is_fast:
                    caps.append("fast")
                raw_label = str(item.get("title") or name.split("/")[-1])
                if has_vision and "vision" not in raw_label.lower():
                    raw_label = f"{raw_label} (Vision)"
                owner = str(item.get("owned_by") or item.get("publisher") or (name.split("/")[0].title() if "/" in name else "Pollinations"))
                models.append(
                    {
                        "id": name,
                        "label": raw_label,
                        "owned_by": owner,
                        "provider": "pollinations",
                        "tier": "fast" if is_fast else "reasoning",
                        "available": is_healthy,
                        "configured": True,
                        "context_window": int(item["context_length"]) if item.get("context_length") else 128000,
                        "capabilities": list(dict.fromkeys(caps)),
                        "input_modalities": inputs,
                        "latency_profile": "ultra-fast" if is_fast else "balanced",
                        "description": desc,
                    }
                )
            if models:
                models.sort(
                    key=lambda m: (
                        0 if m["id"] == self._settings.pollinations_vision_model else 1,
                        0 if "vision" in (m.get("capabilities") or []) else 1,
                        m["label"],
                    )
                )
                self._cached_text_models = models
                self._text_models_cached_at = now
                return [dict(m) for m in models]
            return [dict(m) for m in CURATED_POLLINATIONS_CHAT_MODELS]
        except Exception as exc:
            self._last_live_error = sanitize_error_message(str(exc)) or "Failed to fetch Pollinations text models."
            if self._cached_text_models:
                return [dict(m) for m in self._cached_text_models]
            return [dict(m) for m in CURATED_POLLINATIONS_CHAT_MODELS]

    @staticmethod
    def _extract_delta_content(raw_content: Any) -> str:
        """Normalize SSE delta content whether upstream returns a string or structured part list."""
        if isinstance(raw_content, str):
            return raw_content
        if isinstance(raw_content, list):
            parts: list[str] = []
            for item in raw_content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict):
                    txt = item.get("text") or item.get("content") or ""
                    if isinstance(txt, str):
                        parts.append(txt)
            return "".join(parts)
        return ""

    @staticmethod
    def _prepare_vision_image_url(image_bytes: bytes, mime_type: str = "image/png") -> str:
        """Encode and normalize image bytes safely for OpenAI-compatible multimodal payloads."""
        safe_mime = mime_type if (mime_type or "").startswith("image/") else "image/png"
        out_bytes = image_bytes
        try:
            with Image.open(io.BytesIO(image_bytes)) as img:
                max_dim = max(img.size)
                if max_dim > 2048 or safe_mime not in ("image/png", "image/jpeg", "image/webp") or len(image_bytes) > 3_500_000:
                    work = img.copy()
                    if max_dim > 2048:
                        work.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
                    if work.mode in ("RGBA", "P") and len(image_bytes) > 1_500_000:
                        work = work.convert("RGB")
                        buf = io.BytesIO()
                        work.save(buf, format="JPEG", quality=88, optimize=True)
                        out_bytes = buf.getvalue()
                        safe_mime = "image/jpeg"
                    else:
                        if work.mode not in ("RGB", "RGBA"):
                            work = work.convert("RGB")
                        buf = io.BytesIO()
                        fmt = "PNG" if safe_mime == "image/png" else "JPEG"
                        work.save(buf, format=fmt)
                        out_bytes = buf.getvalue()
                        safe_mime = "image/png" if fmt == "PNG" else "image/jpeg"
        except Exception:
            pass
        b64 = base64.b64encode(out_bytes).decode("ascii")
        return f"data:{safe_mime};base64,{b64}"

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.5,
        max_tokens: int = 1600,
    ) -> AsyncIterator[StreamToken]:
        """Stream OpenAI-compatible text completions from Pollinations AI."""
        if not self.is_configured:
            raise PollinationsNotConfiguredError()

        budget = compute_token_budget(self._settings, requested_max_tokens=max_tokens)
        effective_max = budget.max_completion_tokens
        fitted = compact_messages(messages, max(500, budget.safe_total_budget - effective_max))
        target_model = (model or self._settings.pollinations_vision_model or "openai/gpt-5.4-nano").strip()

        payload = {
            "model": target_model,
            "messages": fitted,
            "temperature": temperature,
            "max_tokens": effective_max,
            "stream": True,
        }

        for attempt in range(MAX_RETRIES + 1):
            emitted = False
            prompt_tokens = 0
            completion_tokens = 0
            try:
                async with self._get_http_client().stream(
                    "POST",
                    POLLINATIONS_CHAT_ENDPOINT,
                    headers={**self._auth_headers(), "Content-Type": "application/json"},
                    json=payload,
                ) as resp:
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                        await resp.aread()
                        await asyncio.sleep(0.9 * (2 ** attempt))
                        continue
                    if resp.status_code >= 400:
                        await resp.aread()
                        self._raise_for_http_error(resp, context_label="chat streaming")

                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_part = line[5:].strip()
                        if data_part == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_part)
                        except json.JSONDecodeError:
                            continue
                        usage = chunk.get("usage")
                        if isinstance(usage, dict):
                            prompt_tokens = int(usage.get("prompt_tokens") or prompt_tokens)
                            completion_tokens = int(usage.get("completion_tokens") or completion_tokens)
                        choices = chunk.get("choices") or []
                        if choices:
                            delta_obj = choices[0].get("delta") or {}
                            text_piece = self._extract_delta_content(delta_obj.get("content"))
                            if text_piece:
                                emitted = True
                                yield StreamToken(delta=text_piece)

                    self._last_live_error = None
                    yield StreamToken(
                        delta="",
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        is_final=True,
                    )
                    return
            except PollinationsUpstreamError:
                raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if not emitted and attempt < MAX_RETRIES:
                    await asyncio.sleep(0.9 * (2 ** attempt))
                    continue
                raise PollinationsUpstreamError(
                    f"Pollinations chat stream failed: {sanitize_error_message(str(exc))}",
                    status_code=504 if isinstance(exc, httpx.TimeoutException) else 502,
                ) from exc

    async def complete_text(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.25,
        max_tokens: int = 900,
    ) -> str:
        """Run a non-streaming chat completion on Pollinations AI."""
        chunks: list[str] = []
        async for tok in self.stream_chat(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            if tok.delta:
                chunks.append(tok.delta)
        return "".join(chunks).strip()

    async def complete_json(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 600,
    ) -> str:
        """Complete a JSON-formatted prompt via Pollinations AI."""
        return await self.complete_text(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    async def analyze_image(
        self,
        *,
        prompt: str,
        image_bytes: bytes | None = None,
        mime_type: str = "image/png",
        images: list[dict[str, Any]] | None = None,
        history: list[dict[str, Any]] | None = None,
        model: str | None = None,
        system_prompt: str | None = None,
    ) -> dict[str, Any]:
        """Understand and analyze one or more uploaded images (OCR, screenshots, objects, documents)."""
        if not self.is_configured:
            raise PollinationsNotConfiguredError()

        image_items: list[dict[str, Any]] = []
        if images:
            for item in images[:4]:
                raw_b = item.get("bytes")
                if raw_b:
                    image_items.append({"bytes": raw_b, "mime_type": item.get("mime_type") or "image/png", "filename": item.get("filename") or "image"})
        elif image_bytes:
            image_items.append({"bytes": image_bytes, "mime_type": mime_type or "image/png", "filename": "image"})

        if not image_items:
            raise PollinationsUpstreamError(
                "No readable image bytes were found to analyze. Please re-attach the image.",
                status_code=400,
                code="POLLINATIONS_EMPTY_IMAGE",
            )

        clean_prompt = (prompt or "Describe and analyze the attached image(s) thoroughly, including any readable text.").strip()
        user_content: list[dict[str, Any]] = [{"type": "text", "text": clean_prompt}]
        for idx, item in enumerate(image_items, start=1):
            data_url = self._prepare_vision_image_url(item["bytes"], item["mime_type"])
            if len(image_items) > 1:
                user_content.append({"type": "text", "text": f"[Image {idx}: {item.get('filename', 'attachment')}]"})
            user_content.append({"type": "image_url", "image_url": {"url": data_url}})

        default_sys = (
            system_prompt
            or "You are AURA AI's visual intelligence engine. Inspect all provided image(s) carefully. "
            "Support accurate OCR text extraction from screenshots and document images, object identification, "
            "UI/error inspection, and structured Markdown formatting. Never fabricate unseen text."
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": default_sys}]
        for msg in (history or [])[-6:]:
            role = msg.get("role")
            txt = (msg.get("content") or "").strip()
            if role in ("user", "assistant") and txt:
                messages.append({"role": role, "content": txt})
        messages.append({"role": "user", "content": user_content})

        primary_vision = (model or self._settings.pollinations_vision_model or "openai/gpt-5.4-nano").strip()
        candidate_models = [primary_vision]
        for fb in ("openai/gpt-5.4-nano", "openai/gpt-6.1-terra", "mistralai/mistral-large-4"):
            if fb not in candidate_models and "deepseek" not in fb:
                candidate_models.append(fb)

        started = time.perf_counter()
        last_exc: Exception | None = None
        for target_model in candidate_models:
            for attempt in range(MAX_RETRIES + 1):
                try:
                    resp = await self._get_http_client().post(
                        POLLINATIONS_CHAT_ENDPOINT,
                        headers={**self._auth_headers(), "Content-Type": "application/json"},
                        json={"model": target_model, "messages": messages, "max_tokens": 1600},
                    )
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                        await asyncio.sleep(0.8 * (2 ** attempt))
                        continue
                    if resp.status_code >= 400:
                        self._raise_for_http_error(resp, context_label="vision analysis")

                    payload = resp.json()
                    choices = payload.get("choices") or []
                    content = (
                        self._extract_delta_content(((choices[0] or {}).get("message") or {}).get("content")).strip()
                        if choices
                        else ""
                    )
                    usage = payload.get("usage") or {}
                    self._last_live_error = None
                    return {
                        "text": content or "I inspected the attached image, but the vision model returned an empty response.",
                        "model": target_model,
                        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                        "completion_tokens": int(usage.get("completion_tokens") or 0),
                        "latency_ms": int((time.perf_counter() - started) * 1000),
                    }
                except PollinationsUpstreamError as exc:
                    last_exc = exc
                    if exc.code in ("POLLINATIONS_AUTH_ERROR", "POLLINATIONS_INSUFFICIENT_CREDITS"):
                        raise
                    break  # try alternate vision model
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    if attempt < MAX_RETRIES:
                        await asyncio.sleep(0.8 * (2 ** attempt))
                        continue
                    break

        if isinstance(last_exc, PollinationsUpstreamError):
            raise last_exc
        raise PollinationsUpstreamError(
            f"Vision analysis is currently unavailable: {sanitize_error_message(str(last_exc or 'upstream error'))}",
            status_code=502,
        )
