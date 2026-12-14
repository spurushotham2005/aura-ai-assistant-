"""Async Groq LLM client wrapper with token budgeting, 413 compaction retry, and exponential backoff."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import groq
from groq import AsyncGroq

from app.core.config import Settings
from app.core.exceptions import (
    GroqNotConfiguredError,
    GroqRateLimitError,
    GroqUpstreamError,
    sanitize_error_message,
)
from app.services.token_manager import (
    compact_messages,
    compute_token_budget,
    estimate_messages_tokens,
)

logger = logging.getLogger("aura.groq")

MAX_RETRIES = 3

CURATED_FALLBACK_MODELS: list[dict[str, Any]] = [
    {
        "id": "openai/gpt-oss-120b",
        "label": "GPT-OSS 120B",
        "owned_by": "OpenAI",
        "provider": "groq",
        "tier": "reasoning",
        "context_window": 131072,
        "capabilities": ["reasoning", "coding", "research", "general"],
        "latency_profile": "balanced",
        "description": "High-capacity flagship for complex reasoning, coding architecture, and research synthesis.",
    },
    {
        "id": "qwen/qwen3.8-27b",
        "label": "Qwen 3.8 27B",
        "owned_by": "Alibaba Cloud",
        "provider": "groq",
        "tier": "reasoning",
        "context_window": 131072,
        "capabilities": ["reasoning", "coding", "multilingual"],
        "latency_profile": "balanced",
        "description": "Strong structured reasoning, mathematics, coding, and multilingual analysis.",
    },
    {
        "id": "openai/gpt-oss-20b",
        "label": "GPT-OSS 20B",
        "owned_by": "OpenAI",
        "provider": "groq",
        "tier": "fast",
        "context_window": 131072,
        "capabilities": ["fast", "general", "voice", "coding"],
        "latency_profile": "ultra-fast",
        "description": "Low-latency conversational and real-time voice response engine.",
    },
    {
        "id": "allam-2-7b",
        "label": "ALLaM 2 7B",
        "owned_by": "SDAIA",
        "provider": "groq",
        "tier": "fast",
        "context_window": 4096,
        "capabilities": ["fast", "general", "arabic"],
        "latency_profile": "ultra-fast",
        "description": "Compact 7B model suited for concise general queries and Arabic tasks.",
    },
]

_GROQ_METADATA_BY_ID: dict[str, dict[str, Any]] = {
    item["id"]: dict(item) for item in CURATED_FALLBACK_MODELS
}

_EXCLUDED_MODEL_SUBSTRINGS = ("whisper", "guard", "tts", "playai", "orpheus", "safeguard")
_FAST_SIZE_RE = re.compile(r"(?:^|[-_/])(7b|8b|9b|20b)(?:$|[-_/])")


@dataclass(slots=True)
class StreamToken:
    """Single streaming chunk or terminal usage telemetry from Groq."""

    delta: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    is_final: bool = False


def is_payload_or_tpm_error(exc: Exception) -> bool:
    """Detect Groq 413 / TPM limit exceeded errors that require shrinking request size."""
    status = getattr(exc, "status_code", None)
    if status == 413:
        return True
    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in ("413", "request too large", "tpm", "tokens per min", "rate_limit_exceeded")
    )


def is_transient_rate_limit(exc: Exception) -> bool:
    """Detect temporary 429 rate-limit errors suitable for exponential backoff."""
    status = getattr(exc, "status_code", None)
    return isinstance(exc, groq.RateLimitError) or status == 429


def _retry_delay_seconds(exc: Exception, attempt: int) -> float:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if headers:
        raw_after = headers.get("retry-after") or headers.get("Retry-After")
        if raw_after:
            try:
                return min(6.0, max(0.5, float(raw_after)))
            except ValueError:
                pass
    return min(6.0, 0.9 * (2 ** attempt))


class GroqClientService:
    """Encapsulates all Groq SDK calls so API keys never leave the backend."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: AsyncGroq | None = (
            AsyncGroq(api_key=settings.groq_api_key) if settings.is_groq_configured else None
        )
        self._cached_models: list[dict[str, Any]] | None = None
        self._models_cached_at: float = 0.0
        self._last_live_error: str | None = None

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    @property
    def last_live_error(self) -> str | None:
        return self._last_live_error

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()

    def _require_client(self) -> AsyncGroq:
        if self._client is None:
            raise GroqNotConfiguredError()
        return self._client

    @staticmethod
    def _reasoning_kwargs(model_id: str, *, fast_mode: bool = False) -> dict[str, Any]:
        lowered = model_id.lower()
        if "gpt-oss" in lowered:
            return {"reasoning_effort": "low"}
        if "qwen3" in lowered and fast_mode:
            return {"reasoning_effort": "none"}
        return {}

    def _prepare_budgeted_payload(
        self,
        messages: list[dict[str, str]],
        requested_max_tokens: int,
    ) -> tuple[list[dict[str, str]], int]:
        budget = compute_token_budget(self._settings, requested_max_tokens=requested_max_tokens)
        effective_max = budget.max_completion_tokens
        max_prompt_tokens = max(500, budget.safe_total_budget - effective_max)
        fitted = compact_messages(messages, max_prompt_tokens)
        return fitted, effective_max

    async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Fetch live chat-capable models from Groq, annotating capability and availability."""
        if not self._client:
            return []

        now = time.monotonic()
        if not force_refresh and self._cached_models is not None and (now - self._models_cached_at) < 300:
            return [dict(m) for m in self._cached_models]

        try:
            response = await self._client.models.list()
            models: list[dict[str, Any]] = []
            for item in getattr(response, "data", []):
                model_id = getattr(item, "id", "")
                if not model_id:
                    continue
                lowered = model_id.lower()
                if any(bad in lowered for bad in _EXCLUDED_MODEL_SUBSTRINGS):
                    continue
                if getattr(item, "active", True) is False:
                    continue
                known = _GROQ_METADATA_BY_ID.get(model_id, {})
                owned_by = getattr(item, "owned_by", None) or known.get("owned_by") or "Groq"
                context_window = getattr(item, "context_window", None) or known.get("context_window")
                tier = known.get("tier") or (
                    "fast"
                    if (_FAST_SIZE_RE.search(lowered) or "instant" in lowered)
                    else "reasoning"
                )
                capabilities = list(
                    known.get("capabilities")
                    or (["fast", "general"] if tier == "fast" else ["reasoning", "coding", "general"])
                )
                latency_profile = known.get("latency_profile") or (
                    "ultra-fast" if tier == "fast" else "balanced"
                )
                models.append(
                    {
                        "id": model_id,
                        "label": known.get("label") or self._humanize_model_id(model_id),
                        "owned_by": owned_by,
                        "provider": "groq",
                        "tier": tier,
                        "available": True,
                        "configured": True,
                        "context_window": int(context_window) if context_window else None,
                        "capabilities": capabilities,
                        "latency_profile": latency_profile,
                        "description": known.get("description")
                        or f"Live Groq chat model ({owned_by}).",
                    }
                )
            if models:
                models.sort(
                    key=lambda m: (
                        0 if m["id"] == self._settings.default_groq_model else 1,
                        0 if m["tier"] == "reasoning" else 1,
                        m["id"],
                    )
                )
                self._cached_models = models
                self._models_cached_at = now
                self._last_live_error = None
                return [dict(m) for m in models]
            self._last_live_error = "No chat-capable models returned by Groq."
            return []
        except groq.AuthenticationError as exc:
            self._last_live_error = sanitize_error_message(str(exc)) or "Invalid Groq API key."
            self._cached_models = []
            self._models_cached_at = now
            return []
        except Exception as exc:
            self._last_live_error = sanitize_error_message(str(exc))
            if self._cached_models:
                return [dict(m) for m in self._cached_models]
            return []

    async def complete_json(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 400,
    ) -> str:
        """Execute a short non-streaming completion expecting JSON output."""
        return await self._complete_with_retry(
            messages=messages,
            model=model or self._settings.router_groq_model,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=True,
        )

    async def complete_text(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 450,
    ) -> str:
        """Execute a bounded non-streaming completion for summarization/handoffs."""
        return await self._complete_with_retry(
            messages=messages,
            model=model or self._settings.router_groq_model,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=False,
        )

    async def _complete_with_retry(
        self,
        *,
        messages: list[dict[str, str]],
        model: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> str:
        client = self._require_client()
        safe_model = (
            self._settings.router_groq_model
            if str(model or "").strip().lower().startswith("sarvam-")
            else model
        )
        working_msgs, effective_max = self._prepare_budgeted_payload(messages, max_tokens)
        extra = self._reasoning_kwargs(safe_model, fast_mode=True)
        kwargs: dict[str, Any] = {
            "model": safe_model,
            "temperature": temperature,
            "stream": False,
            **extra,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = await client.chat.completions.create(
                    messages=working_msgs,  # type: ignore[arg-type]
                    max_completion_tokens=effective_max,
                    **kwargs,
                )
                return resp.choices[0].message.content or ("{}" if json_mode else "")
            except groq.AuthenticationError as exc:
                raise GroqUpstreamError("Invalid Groq API key. Please check your .env configuration.") from exc
            except groq.APIError as exc:
                if is_payload_or_tpm_error(exc) and attempt < MAX_RETRIES:
                    cur_tokens = estimate_messages_tokens(working_msgs)
                    next_target = max(400, int(cur_tokens * 0.55))
                    working_msgs = compact_messages(working_msgs, next_target)
                    effective_max = max(250, int(effective_max * 0.65))
                    delay = _retry_delay_seconds(exc, attempt)
                    logger.warning(
                        "Groq 413/TPM limit hit; compacting request to ~%d tokens and retrying in %.1fs (attempt %d/%d)",
                        estimate_messages_tokens(working_msgs),
                        delay,
                        attempt + 1,
                        MAX_RETRIES,
                    )
                    await asyncio.sleep(delay)
                    continue
                if is_transient_rate_limit(exc) and attempt < MAX_RETRIES:
                    delay = _retry_delay_seconds(exc, attempt)
                    logger.warning(
                        "Groq rate limit hit; backing off %.1fs (attempt %d/%d)",
                        delay,
                        attempt + 1,
                        MAX_RETRIES,
                    )
                    await asyncio.sleep(delay)
                    continue
                if is_payload_or_tpm_error(exc):
                    raise GroqRateLimitError(
                        "This request still exceeds Groq's token-per-minute limit after automatic trimming. "
                        "Try asking a narrower question or wait a few seconds."
                    ) from exc
                if is_transient_rate_limit(exc):
                    raise GroqRateLimitError(
                        "Groq is temporarily busy due to rate limits. Please wait a few seconds and try again."
                    ) from exc
                raise GroqUpstreamError(
                    f"AURA could not complete the AI request: {sanitize_error_message(str(exc))}"
                ) from exc

        raise GroqRateLimitError("Groq rate limit persisted after retries. Please try again shortly.")

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.6,
        max_tokens: int = 1200,
    ) -> AsyncIterator[StreamToken]:
        """Stream token deltas with pre-flight token budgeting and safe 413/429 retry."""
        client = self._require_client()
        target_model = model or self._settings.default_groq_model
        extra = self._reasoning_kwargs(target_model, fast_mode=False)
        working_msgs, effective_max = self._prepare_budgeted_payload(messages, max_tokens)

        for attempt in range(MAX_RETRIES + 1):
            prompt_tokens = 0
            completion_tokens = 0
            yielded_any = False
            try:
                stream = await client.chat.completions.create(
                    model=target_model,
                    messages=working_msgs,  # type: ignore[arg-type]
                    temperature=temperature,
                    max_completion_tokens=effective_max,
                    stream=True,
                    **extra,
                )
                async for chunk in stream:
                    usage = getattr(chunk, "usage", None) or getattr(
                        getattr(chunk, "x_groq", None), "usage", None
                    )
                    if usage is not None:
                        prompt_tokens = int(getattr(usage, "prompt_tokens", prompt_tokens) or 0)
                        completion_tokens = int(getattr(usage, "completion_tokens", completion_tokens) or 0)

                    choices: list[Any] = getattr(chunk, "choices", []) or []
                    if choices:
                        delta_obj = getattr(choices[0], "delta", None)
                        content = getattr(delta_obj, "content", None) if delta_obj else None
                        if content:
                            yielded_any = True
                            yield StreamToken(delta=content)

                yield StreamToken(
                    delta="",
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    is_final=True,
                )
                return
            except groq.AuthenticationError as exc:
                raise GroqUpstreamError("Invalid Groq API key. Please check your .env configuration.") from exc
            except groq.APIError as exc:
                if not yielded_any and is_payload_or_tpm_error(exc) and attempt < MAX_RETRIES:
                    cur_tokens = estimate_messages_tokens(working_msgs)
                    next_target = max(450, int(cur_tokens * 0.55))
                    working_msgs = compact_messages(working_msgs, next_target)
                    effective_max = max(350, int(effective_max * 0.65))
                    delay = _retry_delay_seconds(exc, attempt)
                    logger.warning(
                        "Groq stream 413/TPM limit; compacting prompt to ~%d tokens and retrying in %.1fs (%d/%d)",
                        estimate_messages_tokens(working_msgs),
                        delay,
                        attempt + 1,
                        MAX_RETRIES,
                    )
                    await asyncio.sleep(delay)
                    continue
                if not yielded_any and is_transient_rate_limit(exc) and attempt < MAX_RETRIES:
                    delay = _retry_delay_seconds(exc, attempt)
                    logger.warning(
                        "Groq stream rate limit; backing off %.1fs (%d/%d)",
                        delay,
                        attempt + 1,
                        MAX_RETRIES,
                    )
                    await asyncio.sleep(delay)
                    continue
                if is_payload_or_tpm_error(exc):
                    raise GroqRateLimitError(
                        "This request exceeded Groq's token-per-minute limit even after automatic compaction. "
                        "Try asking a more specific question or wait a few seconds."
                    ) from exc
                if is_transient_rate_limit(exc):
                    raise GroqRateLimitError(
                        "Groq is temporarily rate-limited. Please wait a few seconds and try again."
                    ) from exc
                raise GroqUpstreamError(
                    f"AI response could not be completed: {sanitize_error_message(str(exc))}"
                ) from exc

    @staticmethod
    def _humanize_model_id(model_id: str) -> str:
        tail = model_id.split("/")[-1]
        if tail.startswith("gpt-oss-"):
            return f"GPT-OSS {tail.replace('gpt-oss-', '').upper()}"
        return tail.replace("-", " ").title()
