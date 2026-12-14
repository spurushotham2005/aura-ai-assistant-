"""Unified Intelligent Model Router coordinating Groq, Sarvam AI, Pollinations, and Request Classification."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings
from app.core.exceptions import UnsupportedProviderError
from app.services.groq_client import GroqClientService
from app.services.pollinations_client import PollinationsClientService
from app.services.provider_manager import (
    AIProviderManager,
    PROVIDER_DISPLAY_META,
    SPEED_MODE_AUTO,
    SPEED_MODE_HIGH,
    SPEED_MODE_LOW,
    SPEED_MODE_MEDIUM,
    SUPPORTED_CHAT_PROVIDERS,
    ProviderHealthTracker,
    normalize_speed_mode,
)
from app.services.request_classifier import RequestClassification, classify_request
from app.services.sarvam_client import SarvamClientService

AUTO_MODE_ID = "aura-auto"

_INDIC_SCRIPT_RANGES: tuple[tuple[str, str, str], ...] = (
    ("\u0a80", "\u0aff", "gu-IN"),
    ("\u0900", "\u097f", "hi-IN"),
    ("\u0b80", "\u0bff", "ta-IN"),
    ("\u0c00", "\u0c7f", "te-IN"),
    ("\u0c80", "\u0cff", "kn-IN"),
    ("\u0d00", "\u0d7f", "ml-IN"),
    ("\u0980", "\u09ff", "bn-IN"),
    ("\u0a00", "\u0a7f", "pa-IN"),
    ("\u0b00", "\u0b7f", "od-IN"),
)

_LANGUAGE_NAME_TO_CODE: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(gujarati|kem cho|majama|gujarat)\b", re.I), "gu-IN"),
    (re.compile(r"\b(hindi|hinglish|namaste|kaise ho|kya haal|dhanyawad)\b", re.I), "hi-IN"),
    (re.compile(r"\b(marathi|namaskar)\b", re.I), "mr-IN"),
    (re.compile(r"\b(tamil|vanakkam)\b", re.I), "ta-IN"),
    (re.compile(r"\b(telugu|namaskaram)\b", re.I), "te-IN"),
    (re.compile(r"\b(kannada)\b", re.I), "kn-IN"),
    (re.compile(r"\b(malayalam)\b", re.I), "ml-IN"),
    (re.compile(r"\b(bengali|bangla)\b", re.I), "bn-IN"),
    (re.compile(r"\b(punjabi|gurmukhi)\b", re.I), "pa-IN"),
    (re.compile(r"\b(odia|oriya)\b", re.I), "od-IN"),
)

_PARALLEL_COLLAB_RE = re.compile(
    r"\b(cross[- ]?check|both\s+models|both\s+providers|multi[- ]?model\s+consensus|"
    r"dual\s+perspective|collaborate|verify\s+with\s+both|second\s+opinion)\b",
    re.IGNORECASE,
)

_OUTPUT_INDIC_TRANSLATION_RE = re.compile(
    r"\b(in|to|into)\s+(hindi|gujarati|marathi|tamil|telugu|kannada|malayalam|bengali|punjabi|odia)\b",
    re.IGNORECASE,
)


_POLLINATIONS_MODEL_PREFIXES = (
    "openai/gpt-5",
    "openai/gpt-6",
    "mistralai/",
    "x-ai/",
    "moonshotai/",
    "tencent/",
    "z-ai/",
    "meta/",
    "google/",
    "anthropic/",
    "black-forest-labs/",
    "tongyi-mai/",
    "microsoft/",
)


def infer_provider_from_model(model_id: str | None) -> str | None:
    """Infer chat provider ('sarvam' | 'pollinations' | 'groq' | 'auto') from a model identifier."""
    cleaned = (model_id or "").strip().lower()
    if not cleaned:
        return None
    if "deepseek" in cleaned:
        raise UnsupportedProviderError("deepseek")
    if cleaned in (AUTO_MODE_ID, "auto", SPEED_MODE_HIGH, SPEED_MODE_MEDIUM, SPEED_MODE_LOW):
        return "auto"
    if cleaned.startswith("sarvam-"):
        return "sarvam"
    if cleaned.startswith(_POLLINATIONS_MODEL_PREFIXES):
        return "pollinations"
    return "groq"


def analyze_prompt_language(text: str, voice_language: str | None = None) -> tuple[str, bool, bool]:
    """Return (detected_language_code, is_indian_language, has_indic_script) in <1ms."""
    sample = text or ""
    for ch in sample:
        for lo, hi, code in _INDIC_SCRIPT_RANGES:
            if lo <= ch <= hi:
                resolved = voice_language if (code == "hi-IN" and voice_language == "mr-IN") else code
                return resolved, True, True
        if "\u0600" <= ch <= "\u06ff":
            return "ar", False, False

    for pattern, code in _LANGUAGE_NAME_TO_CODE:
        if pattern.search(sample):
            return code, True, False

    if voice_language and voice_language not in ("auto", "unknown", "en-IN"):
        return voice_language, True, False

    return "en-IN", False, False


@dataclass(slots=True)
class IntelligencePlan:
    """Execution plan emitted by AURA Intelligent Model Router."""

    mode: str  # "auto" | "manual"
    strategy: str  # "groq_only" | "sarvam_only" | "groq_then_sarvam" | "sarvam_then_groq" | "parallel"
    primary_provider: str
    primary_model: str
    secondary_provider: str | None = None
    secondary_model: str | None = None
    task_type: str = "general"
    detected_language: str = "en-IN"
    is_indian_language: bool = False
    reason: str = ""
    speed_mode: str = SPEED_MODE_AUTO
    fallback_used: bool = False
    models_used: list[dict[str, str]] = field(default_factory=list)


class MultiProviderLLMService:
    """Unified Intelligent Model Router backed by AIProviderManager & RequestClassification."""

    def __init__(
        self,
        *,
        settings: Settings,
        groq: GroqClientService,
        sarvam: SarvamClientService,
        pollinations: PollinationsClientService | None = None,
        provider_manager: AIProviderManager | None = None,
    ) -> None:
        self.manager = provider_manager or AIProviderManager(
            settings=settings,
            groq=groq,
            sarvam=sarvam,
            pollinations=pollinations,
        )
        self.settings = settings

    @property
    def groq(self) -> GroqClientService:
        return self.manager.groq

    @groq.setter
    def groq(self, value: GroqClientService) -> None:
        self.manager.groq = value

    @property
    def sarvam(self) -> SarvamClientService:
        return self.manager.sarvam

    @sarvam.setter
    def sarvam(self, value: SarvamClientService) -> None:
        self.manager.sarvam = value

    @property
    def pollinations(self) -> PollinationsClientService:
        return self.manager.pollinations

    @pollinations.setter
    def pollinations(self, value: PollinationsClientService) -> None:
        self.manager.pollinations = value

    @property
    def health(self) -> ProviderHealthTracker:
        return self.manager.health

    def sync_clients(
        self,
        *,
        groq: GroqClientService | None = None,
        sarvam: SarvamClientService | None = None,
        pollinations: PollinationsClientService | None = None,
    ) -> None:
        self.manager.sync_clients(groq=groq, sarvam=sarvam, pollinations=pollinations)

    def resolve_provider_and_model(
        self,
        *,
        requested_provider: str | None = None,
        requested_model: str | None = None,
        conversation_model: str | None = None,
    ) -> tuple[str, str]:
        """Resolve (provider, model_id) validating supported providers cleanly."""
        raw_provider = (requested_provider or "").strip().lower() or None
        if raw_provider is not None and raw_provider not in (*SUPPORTED_CHAT_PROVIDERS, "auto"):
            raise UnsupportedProviderError(raw_provider)

        clean_req_model = (requested_model or "").strip() or None
        clean_conv_model = (conversation_model or "").strip() or None

        if raw_provider == "sarvam":
            if clean_req_model and infer_provider_from_model(clean_req_model) == "sarvam":
                return "sarvam", clean_req_model
            if clean_conv_model and infer_provider_from_model(clean_conv_model) == "sarvam":
                return "sarvam", clean_conv_model
            return "sarvam", self.settings.default_sarvam_model

        if raw_provider == "pollinations":
            if clean_req_model and infer_provider_from_model(clean_req_model) == "pollinations":
                return "pollinations", clean_req_model
            if clean_conv_model and infer_provider_from_model(clean_conv_model) == "pollinations":
                return "pollinations", clean_conv_model
            return "pollinations", self.settings.pollinations_vision_model

        if raw_provider == "groq":
            if clean_req_model and infer_provider_from_model(clean_req_model) == "groq":
                return "groq", clean_req_model
            if clean_conv_model and infer_provider_from_model(clean_conv_model) == "groq":
                return "groq", clean_conv_model
            return "groq", self.settings.default_groq_model

        if clean_req_model and normalize_speed_mode(clean_req_model) is None:
            inferred = infer_provider_from_model(clean_req_model) or "groq"
            return inferred, clean_req_model

        if (
            raw_provider != "auto"
            and normalize_speed_mode(clean_req_model) is None
            and clean_conv_model
            and normalize_speed_mode(clean_conv_model) is None
        ):
            inferred = infer_provider_from_model(clean_conv_model) or "groq"
            return inferred, clean_conv_model

        return "groq", self.settings.default_groq_model

    async def list_all_models(
        self,
        *,
        refresh: bool = False,
        include_unavailable: bool = False,
    ) -> list[dict[str, Any]]:
        return await self.manager.list_chat_models(
            refresh=refresh,
            include_unavailable=include_unavailable,
        )

    async def plan_execution(
        self,
        *,
        user_message: str = "",
        requested_provider: str | None = None,
        requested_model: str | None = None,
        requested_speed_mode: str | None = None,
        conversation_model: str | None = None,
        agent_id: str = "auto",
        estimated_tokens: int = 0,
        voice_mode: bool = False,
        voice_language: str | None = None,
        research_mode: str | None = None,
        has_documents: bool = False,
        classification: RequestClassification | None = None,
    ) -> IntelligencePlan:
        """Select optimal live model dynamically from speed mode, benchmark telemetry, capabilities, and health."""
        raw_provider = (requested_provider or "").strip().lower() or None
        if raw_provider is not None and raw_provider not in (*SUPPORTED_CHAT_PROVIDERS, "auto"):
            raise UnsupportedProviderError(raw_provider)

        clean_req_model = (requested_model or "").strip() or None
        clean_conv_model = (conversation_model or "").strip() or None
        req_speed = normalize_speed_mode(requested_speed_mode) or normalize_speed_mode(clean_req_model)
        conv_speed = normalize_speed_mode(clean_conv_model)

        is_explicit_manual_req = (
            (raw_provider is not None and raw_provider != "auto")
            or (clean_req_model is not None and req_speed is None)
        )
        is_sticky_manual_conv = (
            raw_provider != "auto"
            and req_speed is None
            and clean_req_model is None
            and clean_conv_model is not None
            and conv_speed is None
        )

        lang_code, is_indic, has_indic_script = analyze_prompt_language(
            user_message,
            voice_language=voice_language,
        )

        if is_explicit_manual_req or is_sticky_manual_conv:
            provider, model_id = self.resolve_provider_and_model(
                requested_provider=requested_provider,
                requested_model=requested_model,
                conversation_model=conversation_model,
            )
            return IntelligencePlan(
                mode="manual",
                speed_mode="manual",
                strategy=f"{provider}_only",
                primary_provider=provider,
                primary_model=model_id,
                task_type=agent_id or "general",
                detected_language=lang_code,
                is_indian_language=is_indic,
                reason=f"Pinned to {model_id}",
            )

        selected_speed_mode = req_speed or conv_speed or SPEED_MODE_AUTO

        cls = classification or classify_request(
            user_message,
            is_indian_language=is_indic,
            has_documents=has_documents,
            research_mode=research_mode,
            explicit_agent=agent_id,
        )

        # ---- SPEED-BASED & INTELLIGENT DYNAMIC MODEL ROUTING ----
        catalog = await self.list_all_models(refresh=False, include_unavailable=False)
        groq_ids = [m["id"] for m in catalog if m.get("provider") == "groq"]
        sarvam_ids = [m["id"] for m in catalog if m.get("provider") == "sarvam"]
        poll_ids = [m["id"] for m in catalog if m.get("provider") == "pollinations"]

        groq_auth_ok = self.groq.is_configured and (len(groq_ids) > 0 or not getattr(self.groq, "last_live_error", None))
        sarvam_auth_ok = self.sarvam.is_configured and (len(sarvam_ids) > 0 or not getattr(self.sarvam, "last_live_error", None))
        poll_auth_ok = self.pollinations.is_configured and (len(poll_ids) > 0 or not getattr(self.pollinations, "last_live_error", None))

        groq_ok = groq_auth_ok and self.health.is_healthy("groq")
        sarvam_ok = sarvam_auth_ok and self.health.is_healthy("sarvam")
        poll_ok = poll_auth_ok and self.health.is_healthy("pollinations")
        if not groq_ok and not sarvam_ok and not poll_ok:
            groq_ok = groq_auth_ok
            sarvam_ok = sarvam_auth_ok
            poll_ok = poll_auth_ok

        # Fallback catalog synthesis if test mocks stub is_configured=True with empty live lists
        effective_catalog = list(catalog)
        if not effective_catalog:
            from app.services.groq_client import CURATED_FALLBACK_MODELS
            from app.services.sarvam_client import CURATED_SARVAM_MODELS
            if groq_auth_ok:
                effective_catalog.extend([self.manager.enrich_chat_model({**m, "available": True, "configured": True}) for m in CURATED_FALLBACK_MODELS])
            if sarvam_auth_ok:
                effective_catalog.extend([self.manager.enrich_chat_model({**m, "available": True, "configured": True}) for m in CURATED_SARVAM_MODELS])

        groq_reasoning = self._pick_model(
            groq_ids,
            preferred=(self.settings.default_groq_model, "openai/gpt-oss-120b", "qwen/qwen3.8-27b"),
            fallback=self.settings.default_groq_model,
        )
        sarvam_reasoning = self._pick_model(
            sarvam_ids,
            preferred=(self.settings.default_sarvam_model, "sarvam-105b", "sarvam-105b-conversations"),
            fallback=self.settings.default_sarvam_model,
        )
        sarvam_fast = self._pick_model(
            sarvam_ids,
            preferred=("sarvam-105b-conversations", self.settings.default_sarvam_model, "sarvam-105b"),
            fallback="sarvam-105b-conversations",
        )

        msg = (user_message or "").strip()
        word_count = len(msg.split())
        has_code = cls.category == "coding" or agent_id == "coding"
        has_math = cls.category == "complex_math"
        has_research = cls.category == "web_research" or bool(research_mode) or agent_id == "research"
        has_long = cls.category == "long_explanation" or estimated_tokens >= 2600 or (has_documents and word_count >= 22)
        wants_parallel = bool(_PARALLEL_COLLAB_RE.search(msg))
        wants_indic_translation_delivery = bool(_OUTPUT_INDIC_TRANSLATION_RE.search(msg))

        task_type = cls.category if cls.category != "fast_qa" else ("voice" if voice_mode else "fast_qa")

        # 1. Explicit dual-perspective collaboration (works cleanly under AURA AUTO / HIGH / MEDIUM)
        if wants_parallel and groq_ok and sarvam_ok and not voice_mode and selected_speed_mode != SPEED_MODE_LOW:
            return IntelligencePlan(
                mode="auto",
                speed_mode=selected_speed_mode,
                strategy="parallel",
                primary_provider="groq",
                primary_model=groq_reasoning,
                secondary_provider="sarvam",
                secondary_model=sarvam_reasoning,
                task_type=task_type,
                detected_language=lang_code,
                is_indian_language=is_indic,
                reason="Unified multi-model synthesis enabled",
            )

        # 2. Indic script coding -> Sarvam interprets -> Groq codes
        if (
            has_indic_script
            and (has_code or has_math)
            and sarvam_ok
            and groq_ok
            and not voice_mode
            and selected_speed_mode in (SPEED_MODE_AUTO, SPEED_MODE_HIGH, SPEED_MODE_MEDIUM)
        ):
            return IntelligencePlan(
                mode="auto",
                speed_mode=selected_speed_mode,
                strategy="sarvam_then_groq",
                primary_provider="groq",
                primary_model=groq_reasoning,
                secondary_provider="sarvam",
                secondary_model=sarvam_fast,
                task_type="indic_technical",
                detected_language=lang_code,
                is_indian_language=True,
                reason=f"Multilingual technical interpretation ({lang_code})",
            )

        # 3. Complex coding / research explained in Indic language -> Groq structures -> Sarvam delivers
        if (
            (wants_indic_translation_delivery or is_indic)
            and (has_code or has_research or has_long or wants_indic_translation_delivery or word_count >= 22)
            and not has_indic_script
            and groq_ok
            and sarvam_ok
            and not voice_mode
            and selected_speed_mode in (SPEED_MODE_AUTO, SPEED_MODE_HIGH, SPEED_MODE_MEDIUM)
        ):
            return IntelligencePlan(
                mode="auto",
                speed_mode=selected_speed_mode,
                strategy="groq_then_sarvam",
                primary_provider="sarvam",
                primary_model=sarvam_reasoning,
                secondary_provider="groq",
                secondary_model=groq_reasoning,
                task_type="indic_technical",
                detected_language=lang_code,
                is_indian_language=True,
                reason=f"Technical analysis delivered in {lang_code}",
            )

        # 4. Determine effective scoring tier based on user's selected speed preference
        if selected_speed_mode == SPEED_MODE_AUTO:
            if voice_mode and not (has_code or has_research or has_math):
                scoring_tier = SPEED_MODE_LOW
                tier_label = "AURA AUTO (Low-latency voice)"
            elif has_code or has_research or has_long:
                scoring_tier = SPEED_MODE_HIGH
                tier_label = "AURA AUTO (Maximum intelligence)"
            elif has_math:
                scoring_tier = SPEED_MODE_MEDIUM
                tier_label = "AURA AUTO (Mathematical reasoning)"
            elif is_indic:
                scoring_tier = SPEED_MODE_LOW if word_count <= 20 else SPEED_MODE_HIGH
                tier_label = f"AURA AUTO (Multilingual {lang_code})"
            elif word_count <= 10 and task_type == "fast_qa":
                scoring_tier = SPEED_MODE_LOW
                tier_label = "AURA AUTO (Fast response)"
            else:
                scoring_tier = SPEED_MODE_MEDIUM
                tier_label = "AURA AUTO (Balanced intelligence)"
        elif selected_speed_mode == SPEED_MODE_HIGH:
            scoring_tier = SPEED_MODE_HIGH
            tier_label = "HIGH (Maximum Intelligence)"
        elif selected_speed_mode == SPEED_MODE_LOW:
            scoring_tier = SPEED_MODE_LOW
            tier_label = "LOW (Fast Responses)"
        else:
            scoring_tier = SPEED_MODE_MEDIUM
            tier_label = "MEDIUM (Balanced Performance)"

        # Arabic concise optimization when applicable
        effective_task_type = task_type
        if selected_speed_mode == SPEED_MODE_LOW and has_code:
            effective_task_type = "coding"

        best, ranked = self.manager.select_best_model(
            effective_catalog,
            speed_mode=scoring_tier,
            task_type=effective_task_type,
            is_indian_language=is_indic,
            lang_code=lang_code,
            requires_vision=False,
        )

        # If provider circuit breakers cleared temporarily, re-evaluate without cooldown gate
        if best is None and effective_catalog:
            for item in effective_catalog:
                prov = str(item.get("provider") or "").lower()
                if (prov == "groq" and groq_auth_ok) or (prov == "sarvam" and sarvam_auth_ok) or (prov == "pollinations" and poll_auth_ok):
                    best = item
                    break

        if best:
            chosen_provider = str(best.get("provider") or "groq").lower()
            chosen_model = str(best["id"])
            reason_suffix = (
                f"ttft={int(best['ttft_ms'])}ms" if best.get("ttft_ms") is not None else "telemetry"
            )
            return IntelligencePlan(
                mode="auto",
                speed_mode=selected_speed_mode,
                strategy=f"{chosen_provider}_only",
                primary_provider=chosen_provider,
                primary_model=chosen_model,
                task_type=task_type,
                detected_language=lang_code,
                is_indian_language=is_indic,
                reason=f"{tier_label} · {best.get('label', chosen_model)} ({reason_suffix})",
            )

        return IntelligencePlan(
            mode="auto",
            speed_mode=selected_speed_mode,
            strategy="groq_only",
            primary_provider="groq",
            primary_model=self.settings.default_groq_model,
            task_type=task_type,
            detected_language=lang_code,
            is_indian_language=is_indic,
            reason="Default unconfigured fallback",
        )

    def get_auto_fallback(
        self,
        plan: IntelligencePlan,
        failed_provider: str,
        *,
        catalog: list[dict[str, Any]] | None = None,
    ) -> tuple[str, str] | None:
        """Return capability-matched alternate healthy provider & model for any managed speed mode."""
        if plan.mode != "auto":
            return None

        requires_heavy_reasoning = plan.task_type in (
            "coding",
            "complex_math",
            "long_explanation",
            "web_research",
            "indic_technical",
        )

        if catalog:
            best, _ = self.manager.select_best_model(
                catalog,
                speed_mode=plan.speed_mode,
                task_type=plan.task_type,
                is_indian_language=plan.is_indian_language,
                lang_code=plan.detected_language,
                exclude_providers={failed_provider},
            )
            if best:
                return str(best["provider"]), str(best["id"])

        order = {
            "groq": ["sarvam", "pollinations"],
            "sarvam": ["groq", "pollinations"],
            "pollinations": ["groq", "sarvam"],
        }.get(failed_provider, ["groq", "sarvam", "pollinations"])

        target_tier = plan.speed_mode if plan.speed_mode in (SPEED_MODE_HIGH, SPEED_MODE_MEDIUM, SPEED_MODE_LOW) else SPEED_MODE_MEDIUM

        for cand in order:
            if not self.health.is_healthy(cand):
                continue
            if cand == "groq" and self.groq.is_configured and not getattr(self.groq, "last_live_error", None):
                if plan.task_type == "voice" or target_tier == SPEED_MODE_LOW:
                    fb_model = "qwen/qwen3.8-27b" if plan.task_type in ("coding", "complex_math") else self.settings.router_groq_model
                elif plan.task_type == "complex_math" or target_tier == SPEED_MODE_MEDIUM:
                    fb_model = "qwen/qwen3.8-27b"
                else:
                    fb_model = self.settings.default_groq_model
                return "groq", fb_model
            if cand == "sarvam" and self.sarvam.is_configured and not getattr(self.sarvam, "last_live_error", None):
                fb_model = (
                    "sarvam-105b-conversations"
                    if (plan.task_type == "voice" or (target_tier == SPEED_MODE_LOW and not requires_heavy_reasoning))
                    else self.settings.default_sarvam_model
                )
                return "sarvam", fb_model
            if cand == "pollinations" and self.pollinations.is_configured and not getattr(self.pollinations, "last_live_error", None):
                fb_model = (
                    "openai/gpt-6.2-sol"
                    if (requires_heavy_reasoning or target_tier == SPEED_MODE_HIGH)
                    else self.settings.pollinations_vision_model
                )
                return "pollinations", fb_model
        return None

    @staticmethod
    def _pick_model(
        available_ids: list[str],
        *,
        preferred: tuple[str, ...],
        fallback: str,
    ) -> str:
        if available_ids:
            avail_set = set(available_ids)
            for candidate in preferred:
                if candidate and candidate in avail_set:
                    return candidate
            return available_ids[0]
        return fallback

    def get_client(self, provider: str) -> GroqClientService | SarvamClientService | PollinationsClientService:
        return self.manager.get_client(provider)

    async def get_provider_status(self, *, refresh: bool = False) -> dict[str, Any]:
        return await self.manager.get_provider_status(refresh=refresh)
