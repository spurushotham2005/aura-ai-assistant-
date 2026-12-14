"""Centralized AI Provider Manager for Groq, Sarvam AI, Pollinations AI, and Jina AI."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.core.exceptions import UnsupportedProviderError
from app.services.groq_client import CURATED_FALLBACK_MODELS, GroqClientService
from app.services.pollinations_client import (
    CURATED_POLLINATIONS_CHAT_MODELS,
    CURATED_POLLINATIONS_IMAGE_MODELS,
    PollinationsClientService,
)
from app.services.sarvam_client import CURATED_SARVAM_MODELS, SarvamClientService

SUPPORTED_CHAT_PROVIDERS = ("groq", "sarvam", "pollinations")

SPEED_MODE_AUTO = "aura-auto"
SPEED_MODE_HIGH = "high"
SPEED_MODE_MEDIUM = "medium"
SPEED_MODE_LOW = "low"
SPEED_MODES: tuple[str, ...] = (SPEED_MODE_AUTO, SPEED_MODE_HIGH, SPEED_MODE_MEDIUM, SPEED_MODE_LOW)

SPEED_MODE_CATALOG: dict[str, dict[str, str]] = {
    SPEED_MODE_AUTO: {
        "id": SPEED_MODE_AUTO,
        "label": "AURA AUTO",
        "icon": "",
        "subtitle": "Automatic Selection",
        "description": "Automatically chooses the best model.",
    },
    SPEED_MODE_HIGH: {
        "id": SPEED_MODE_HIGH,
        "label": "HIGH",
        "icon": "",
        "subtitle": "Maximum Intelligence",
        "description": "Maximum intelligence and advanced reasoning.",
    },
    SPEED_MODE_MEDIUM: {
        "id": SPEED_MODE_MEDIUM,
        "label": "MEDIUM",
        "icon": "",
        "subtitle": "Balanced Performance",
        "description": "Balanced speed and intelligence.",
    },
    SPEED_MODE_LOW: {
        "id": SPEED_MODE_LOW,
        "label": "LOW",
        "icon": "",
        "subtitle": "Fast Responses",
        "description": "Fast responses and low latency.",
    },
}

# Initial measured TTFT & total latency baselines (ms) recorded from live API probes.
# Live streaming calls update per-model EMA continuously at runtime.
MEASURED_MODEL_BASELINES: dict[str, tuple[float, float]] = {
    "openai/gpt-oss-120b": (598.0, 600.0),
    "qwen/qwen3.8-27b": (191.0, 191.0),
    "openai/gpt-oss-20b": (245.0, 421.0),
    "allam-2-7b": (229.0, 233.0),
    "sarvam-105b": (665.0, 673.0),
    "sarvam-105b-conversations": (187.0, 188.0),
    "openai/gpt-5.4-nano": (1945.0, 2160.0),
    "openai/gpt-6.2-sol": (3020.0, 3667.0),
    "mistralai/mistral-large-4": (1250.0, 1650.0),
}

_LATENCY_PROFILE_PRIORS: dict[str, tuple[float, float]] = {
    "ultra-fast": (240.0, 360.0),
    "fast": (320.0, 460.0),
    "balanced": (650.0, 820.0),
}

_KNOWN_CHAT_MODEL_DEFAULTS: dict[str, dict[str, Any]] = {
    str(item["id"]): dict(item)
    for item in (*CURATED_FALLBACK_MODELS, *CURATED_SARVAM_MODELS, *CURATED_POLLINATIONS_CHAT_MODELS)
}


def normalize_speed_mode(value: str | None) -> str | None:
    """Normalize accepted speed preference values ('aura-auto' | 'high' | 'medium' | 'low')."""
    raw = (value or "").strip().lower()
    if not raw:
        return None
    if raw in ("aura-auto", "auto"):
        return SPEED_MODE_AUTO
    if raw in (SPEED_MODE_HIGH, SPEED_MODE_MEDIUM, SPEED_MODE_LOW):
        return raw
    return None

PROVIDER_DISPLAY_META: dict[str, dict[str, str]] = {
    "groq": {
        "name": "Groq",
        "role": "Fast conversational inference, software engineering, and complex reasoning LLMs",
    },
    "sarvam": {
        "name": "Sarvam AI",
        "role": "Multilingual & Indian-language LLMs, plus speech-to-text and text-to-speech",
    },
    "pollinations": {
        "name": "Pollinations AI",
        "role": "Image generation, iterative image editing, and visual understanding",
    },
    "jina": {
        "name": "Jina AI",
        "role": "Live web search, webpage extraction, and grounded citations",
    },
}


@dataclass
class ProviderHealthState:
    ema_latency_ms: float = 0.0
    failures: int = 0
    cooldown_until: float = 0.0
    last_error: str | None = None


@dataclass
class ModelTelemetryState:
    ttft_ema_ms: float = 0.0
    avg_latency_ms: float = 0.0
    sample_count: int = 0
    failures: int = 0
    cooldown_until: float = 0.0
    last_error: str | None = None
    is_live_sample: bool = False


def compute_intelligence_score(model_meta: dict[str, Any]) -> float:
    """Compute capability richness purely from verified capabilities, context window, and tier."""
    caps = {str(c).lower() for c in (model_meta.get("capabilities") or [])}
    ctx = int(model_meta.get("context_window") or 32768)
    tier = str(model_meta.get("tier") or "balanced").lower()

    score = 0.16
    if "reasoning" in caps or tier == "reasoning":
        score += 0.34
    if "coding" in caps:
        score += 0.22
    if "research" in caps:
        score += 0.16
    if "vision" in caps:
        score += 0.06
    if ctx >= 100000:
        score += 0.10
    elif ctx >= 32000:
        score += 0.06
    elif ctx >= 8192:
        score += 0.02
    return min(1.0, round(score, 4))


def compute_speed_score(metrics: dict[str, Any]) -> float:
    """Compute 0..1 latency efficiency score from measured TTFT and average total response latency."""
    ttft_ms = float(metrics.get("ttft_ms") or 650.0)
    avg_lat_ms = float(metrics.get("avg_latency_ms") or 800.0)
    ttft_norm = max(0.0, min(1.0, 1.0 - max(0.0, ttft_ms - 120.0) / 1800.0))
    lat_norm = max(0.0, min(1.0, 1.0 - max(0.0, avg_lat_ms - 150.0) / 2200.0))
    return round((0.62 * ttft_norm) + (0.38 * lat_norm), 4)


def derive_model_speed_tiers(model_meta: dict[str, Any], metrics: dict[str, Any]) -> list[str]:
    """Categorize a model across HIGH / MEDIUM / LOW using measured speed & verified capabilities."""
    caps = {str(c).lower() for c in (model_meta.get("capabilities") or [])}
    inputs = {str(x).lower() for x in (model_meta.get("input_modalities") or ["text"])}
    ctx = int(model_meta.get("context_window") or 32768)
    intel = compute_intelligence_score(model_meta)
    ttft_ms = float(metrics.get("ttft_ms") or 650.0)
    avg_lat_ms = float(metrics.get("avg_latency_ms") or 800.0)

    tiers: list[str] = []
    if intel >= 0.72 or ("reasoning" in caps and "coding" in caps and ctx >= 32768):
        tiers.append(SPEED_MODE_HIGH)
    if (intel >= 0.44 and avg_lat_ms <= 2600.0) or ("image" in inputs and ttft_ms <= 2200.0):
        tiers.append(SPEED_MODE_MEDIUM)
    if (ttft_ms <= 460.0 and avg_lat_ms <= 720.0) or (
        "image" in inputs and "fast" in caps and ttft_ms <= 2200.0
    ):
        tiers.append(SPEED_MODE_LOW)
    if not tiers:
        tiers.append(SPEED_MODE_MEDIUM)
    return tiers


def score_model_for_mode(
    model_meta: dict[str, Any],
    metrics: dict[str, Any],
    *,
    speed_mode: str,
    task_type: str = "fast_qa",
    is_indian_language: bool = False,
    lang_code: str = "en-IN",
    requires_vision: bool = False,
) -> float:
    """Dynamically rank a candidate model using measured speed, capabilities, modalities, and health."""
    if not model_meta.get("available", True) or not model_meta.get("configured", True):
        return -10.0

    inputs = {str(x).lower() for x in (model_meta.get("input_modalities") or ["text"])}
    caps = {str(c).lower() for c in (model_meta.get("capabilities") or [])}
    if requires_vision and ("image" not in inputs and "vision" not in caps):
        return -10.0

    provider = str(model_meta.get("provider") or "groq").lower()
    ctx = int(model_meta.get("context_window") or 32768)
    intel = compute_intelligence_score(model_meta)
    speed = compute_speed_score(metrics)

    # Task capability fit
    task_fit = 0.0
    if task_type == "coding":
        task_fit += 0.28 if "coding" in caps else -0.35
        if ctx < 8192:
            task_fit -= 0.25
    elif task_type == "complex_math":
        task_fit += 0.30 if "reasoning" in caps else -0.30
        if "multilingual" in caps and "coding" in caps and "research" not in caps:
            # Structured math reasoning boost
            task_fit += 0.08
    elif task_type in ("web_research", "long_explanation", "indic_technical"):
        task_fit += 0.20 if ("research" in caps or "reasoning" in caps) else -0.18
        if ctx < 8192:
            task_fit -= 0.25
    elif task_type in ("fast_qa", "voice"):
        if "fast" in caps or speed >= 0.85:
            task_fit += 0.14
        if "general" in caps:
            task_fit += 0.06
    elif task_type == "image_understanding" or requires_vision:
        task_fit += 0.30 if "vision" in caps else 0.0
        if "ocr" in caps:
            task_fit += 0.08

    # Language fit
    lang_fit = 0.0
    if is_indian_language:
        if "indic" in caps or provider == "sarvam":
            lang_fit += 0.45
        elif "multilingual" in caps:
            lang_fit += 0.14
    elif lang_code == "ar" and "arabic" in caps and task_type not in ("long_explanation", "web_research"):
        lang_fit += 0.42
    else:
        if provider == "groq":
            lang_fit += 0.08
        elif provider == "sarvam":
            lang_fit -= 0.06
        elif provider == "pollinations" and not requires_vision:
            # Prefer ultra-fast Groq/Sarvam text networks unless vision or fallback required
            lang_fit -= 0.12

    mode = normalize_speed_mode(speed_mode) or SPEED_MODE_AUTO
    if mode == SPEED_MODE_HIGH:
        base = (0.78 * intel) + (0.12 * speed)
        # Flagship research/coding/reasoning capability bonus on HIGH even if slightly higher latency
        if "research" in caps and "coding" in caps and "reasoning" in caps:
            base += 0.12
    elif mode == SPEED_MODE_LOW:
        base = (0.16 * intel) + (0.84 * speed)
        # Prefer models explicitly tuned for low-latency / general quick dialogue on basic non-math queries
        if "fast" in caps and task_type in ("fast_qa", "voice", "general"):
            base += 0.12
        # Reward larger safe context only for coding on LOW so short-context specialists stay crisp Q&A focused
        if task_type == "coding" and ctx >= 32768:
            base += 0.12
    else:
        # MEDIUM & balanced selection: equal harmony between reasoning strength & live latency
        base = (0.50 * intel) + (0.50 * speed)

    health_bonus = 0.0 if metrics.get("healthy", True) else -0.85
    return round(base + task_fit + lang_fit + health_bonus, 4)


class ProviderHealthTracker:
    """Tracks provider & per-model TTFT/latency EMA and failure cooldowns for automatic fallback."""

    def __init__(self) -> None:
        self._states: dict[str, ProviderHealthState] = {
            "groq": ProviderHealthState(),
            "sarvam": ProviderHealthState(),
            "pollinations": ProviderHealthState(),
        }
        self._model_states: dict[str, ModelTelemetryState] = {}

    def is_healthy(self, provider: str) -> bool:
        st = self._states.get(provider)
        if not st:
            return True
        return time.monotonic() >= st.cooldown_until

    def is_model_healthy(self, model_id: str) -> bool:
        st = self._model_states.get(model_id)
        if not st:
            return True
        return time.monotonic() >= st.cooldown_until

    def record_success(self, provider: str, latency_ms: float) -> None:
        st = self._states.setdefault(provider, ProviderHealthState())
        st.failures = 0
        st.cooldown_until = 0.0
        st.last_error = None
        if st.ema_latency_ms <= 0:
            st.ema_latency_ms = float(latency_ms)
        else:
            st.ema_latency_ms = (0.3 * float(latency_ms)) + (0.7 * st.ema_latency_ms)

    def record_model_success(
        self,
        model_id: str,
        *,
        latency_ms: float,
        ttft_ms: float | None = None,
        provider: str | None = None,
    ) -> None:
        if provider:
            self.record_success(provider, latency_ms)
        if not model_id:
            return
        st = self._model_states.setdefault(model_id, ModelTelemetryState())
        st.failures = 0
        st.cooldown_until = 0.0
        st.last_error = None
        st.sample_count += 1
        st.is_live_sample = True
        eff_ttft = float(ttft_ms if ttft_ms is not None and ttft_ms >= 0 else min(latency_ms, max(80.0, latency_ms * 0.72)))
        if st.avg_latency_ms <= 0:
            st.avg_latency_ms = float(latency_ms)
            st.ttft_ema_ms = eff_ttft
        else:
            st.avg_latency_ms = (0.35 * float(latency_ms)) + (0.65 * st.avg_latency_ms)
            st.ttft_ema_ms = (0.35 * eff_ttft) + (0.65 * st.ttft_ema_ms)

    def record_failure(
        self,
        provider: str,
        *,
        error: str | None = None,
        cooldown_seconds: float = 35.0,
        hard_error: bool = False,
    ) -> None:
        st = self._states.setdefault(provider, ProviderHealthState())
        st.failures += 1
        duration = 120.0 if hard_error else min(90.0, cooldown_seconds * st.failures)
        st.cooldown_until = time.monotonic() + duration
        st.last_error = error

    def record_model_failure(
        self,
        model_id: str,
        *,
        error: str | None = None,
        cooldown_seconds: float = 45.0,
        hard_error: bool = False,
        provider: str | None = None,
    ) -> None:
        if provider:
            self.record_failure(provider, error=error, cooldown_seconds=cooldown_seconds, hard_error=hard_error)
        if not model_id:
            return
        st = self._model_states.setdefault(model_id, ModelTelemetryState())
        st.failures += 1
        duration = 120.0 if hard_error else min(90.0, cooldown_seconds * st.failures)
        st.cooldown_until = time.monotonic() + duration
        st.last_error = error

    def get_model_metrics(self, model_id: str, *, latency_profile: str = "balanced") -> dict[str, Any]:
        st = self._model_states.get(model_id)
        now = time.monotonic()
        if st and st.sample_count > 0:
            ttft_ms = round(st.ttft_ema_ms, 1)
            avg_lat_ms = round(st.avg_latency_ms, 1)
            healthy = now >= st.cooldown_until
            samples = st.sample_count
            live = True
        else:
            prior = MEASURED_MODEL_BASELINES.get(model_id) or _LATENCY_PROFILE_PRIORS.get(
                (latency_profile or "balanced").lower(),
                (650.0, 820.0),
            )
            ttft_ms, avg_lat_ms = prior
            healthy = True if not st else (now >= st.cooldown_until)
            samples = 0
            live = False
        metrics = {
            "ttft_ms": ttft_ms,
            "avg_latency_ms": avg_lat_ms,
            "healthy": healthy,
            "sample_count": samples,
            "is_live_sample": live,
        }
        metrics["speed_score"] = compute_speed_score(metrics)
        return metrics

    def snapshot(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        return {
            name: {
                "healthy": now >= st.cooldown_until,
                "ema_latency_ms": round(st.ema_latency_ms, 1),
                "failures": st.failures,
                "cooldown_remaining_s": max(0, round(st.cooldown_until - now, 1)),
            }
            for name, st in self._states.items()
        }


class AIProviderManager:
    """Centralizes backend AI clients, model discovery, health checks, and secret-safe status."""

    def __init__(
        self,
        *,
        settings: Settings,
        groq: GroqClientService,
        sarvam: SarvamClientService,
        pollinations: PollinationsClientService | None = None,
    ) -> None:
        self.settings = settings
        self.groq = groq
        self.sarvam = sarvam
        self.pollinations = pollinations or PollinationsClientService(settings)
        self.health = ProviderHealthTracker()

    def sync_clients(
        self,
        *,
        groq: GroqClientService | None = None,
        sarvam: SarvamClientService | None = None,
        pollinations: PollinationsClientService | None = None,
    ) -> None:
        if groq is not None:
            self.groq = groq
        if sarvam is not None:
            self.sarvam = sarvam
        if pollinations is not None:
            self.pollinations = pollinations

    def get_client(self, provider: str) -> GroqClientService | SarvamClientService | PollinationsClientService:
        normalized = (provider or "groq").strip().lower()
        if normalized == "sarvam":
            return self.sarvam
        if normalized == "pollinations":
            return self.pollinations
        if normalized == "groq":
            return self.groq
        raise UnsupportedProviderError(normalized)

    async def safe_list_models(self, client: Any, *, refresh: bool = False) -> list[dict[str, Any]]:
        list_fn = getattr(client, "list_models", None)
        if not callable(list_fn):
            return []
        try:
            items = await list_fn(force_refresh=refresh)
            return [dict(m) for m in (items or []) if "deepseek" not in str((m or {}).get("id") or "").lower()]
        except Exception:
            return []

    async def safe_list_text_models(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        fn = getattr(self.pollinations, "list_text_models", None)
        if not callable(fn):
            return []
        try:
            items = await fn(force_refresh=refresh)
            return [dict(m) for m in (items or []) if "deepseek" not in str((m or {}).get("id") or "").lower()]
        except Exception:
            return []

    def enrich_chat_model(self, model_meta: dict[str, Any]) -> dict[str, Any]:
        """Fill verified capability metadata & live speed telemetry on any chat/vision model entry."""
        item = dict(model_meta)
        mid = str(item.get("id") or "")
        defaults = _KNOWN_CHAT_MODEL_DEFAULTS.get(mid, {})
        if not item.get("label"):
            item["label"] = defaults.get("label") or mid.split("/")[-1]
        if not item.get("owned_by"):
            item["owned_by"] = defaults.get("owned_by") or "AURA"
        if not item.get("capabilities"):
            item["capabilities"] = list(defaults.get("capabilities") or (["fast", "general"] if item.get("tier") == "fast" else ["reasoning", "general"]))
        if not item.get("context_window") and defaults.get("context_window"):
            item["context_window"] = defaults["context_window"]
        if not item.get("input_modalities"):
            item["input_modalities"] = list(defaults.get("input_modalities") or ["text"])
        if not item.get("latency_profile"):
            item["latency_profile"] = defaults.get("latency_profile") or ("fast" if item.get("tier") == "fast" else "balanced")
        if not item.get("description") and defaults.get("description"):
            item["description"] = defaults["description"]

        metrics = self.health.get_model_metrics(mid, latency_profile=str(item.get("latency_profile") or "balanced"))
        item["ttft_ms"] = metrics["ttft_ms"]
        item["avg_latency_ms"] = metrics["avg_latency_ms"]
        item["speed_tiers"] = derive_model_speed_tiers(item, metrics)
        return item

    def select_best_model(
        self,
        catalog: list[dict[str, Any]],
        *,
        speed_mode: str,
        task_type: str = "fast_qa",
        is_indian_language: bool = False,
        lang_code: str = "en-IN",
        requires_vision: bool = False,
        exclude_providers: set[str] | None = None,
        exclude_models: set[str] | None = None,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """Select highest-scoring available model dynamically for speed_mode and task context."""
        ex_providers = {p.lower() for p in (exclude_providers or set())}
        ex_models = set(exclude_models or set())
        scored: list[tuple[float, dict[str, Any]]] = []

        for raw in catalog:
            m = self.enrich_chat_model(raw)
            prov = str(m.get("provider") or "groq").lower()
            mid = str(m.get("id") or "")
            if prov in ex_providers or mid in ex_models:
                continue
            if not m.get("available", True) or not m.get("configured", True):
                continue
            if not self.health.is_healthy(prov) or not self.health.is_model_healthy(mid):
                continue
            metrics = self.health.get_model_metrics(mid, latency_profile=str(m.get("latency_profile") or "balanced"))
            score = score_model_for_mode(
                m,
                metrics,
                speed_mode=speed_mode,
                task_type=task_type,
                is_indian_language=is_indian_language,
                lang_code=lang_code,
                requires_vision=requires_vision,
            )
            if score > -5.0:
                scored.append((score, m))

        if not scored and (ex_providers or ex_models):
            # Ignore exclusions only as last resort; never violate provider auth/configuration
            return None, []

        scored.sort(key=lambda pair: (-pair[0], float(pair[1].get("avg_latency_ms") or 9999.0)))
        ranked = [m for _s, m in scored]
        return (ranked[0] if ranked else None), ranked

    async def list_chat_models(
        self,
        *,
        refresh: bool = False,
        include_unavailable: bool = False,
    ) -> list[dict[str, Any]]:
        groq_models, sarvam_models, poll_chat_models = await asyncio.gather(
            self.safe_list_models(self.groq, refresh=refresh),
            self.safe_list_models(self.sarvam, refresh=refresh),
            self.safe_list_text_models(refresh=refresh),
        )
        if include_unavailable and not sarvam_models and not self.sarvam.is_configured:
            sarvam_models = [
                {**dict(item), "available": False, "configured": False}
                for item in CURATED_SARVAM_MODELS
            ]
        if include_unavailable and not groq_models and not self.groq.is_configured:
            groq_models = [
                {**dict(item), "available": False, "configured": False}
                for item in CURATED_FALLBACK_MODELS
            ]
        if include_unavailable and not poll_chat_models and not self.pollinations.is_configured:
            poll_chat_models = [
                {**dict(item), "available": False, "configured": False}
                for item in CURATED_POLLINATIONS_CHAT_MODELS
            ]
        return [
            self.enrich_chat_model(m)
            for m in (*groq_models, *sarvam_models, *poll_chat_models)
        ]

    async def list_image_models(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        models = await self.safe_list_models(self.pollinations, refresh=refresh)
        if not self.pollinations.is_configured:
            return [
                {**dict(item), "available": False, "configured": False}
                for item in CURATED_POLLINATIONS_IMAGE_MODELS
            ]
        return models or [dict(item) for item in CURATED_POLLINATIONS_IMAGE_MODELS]

    async def get_provider_status(self, *, refresh: bool = False) -> dict[str, Any]:
        groq_live, sarvam_live, poll_models, poll_text_live = await asyncio.gather(
            self.safe_list_models(self.groq, refresh=refresh),
            self.safe_list_models(self.sarvam, refresh=refresh),
            self.safe_list_models(self.pollinations, refresh=refresh),
            self.safe_list_text_models(refresh=refresh),
        )

        def _resolve_status(client: Any, live_models: list[dict[str, Any]]) -> tuple[str, str | None]:
            err = getattr(client, "last_live_error", None)
            if not client.is_configured:
                return "not_configured", None
            if err and not live_models:
                return "error", err
            return "ready", None

        groq_status, groq_err = _resolve_status(self.groq, groq_live)
        sarvam_status, sarvam_err = _resolve_status(self.sarvam, sarvam_live)
        poll_status, poll_err = _resolve_status(self.pollinations, poll_models)

        enriched_groq = [self.enrich_chat_model(m) for m in groq_live]
        enriched_sarvam = [self.enrich_chat_model(m) for m in sarvam_live]
        enriched_poll_chat = [self.enrich_chat_model(m) for m in poll_text_live]
        all_live_chat = [*enriched_groq, *enriched_sarvam, *enriched_poll_chat]

        speed_modes_payload: list[dict[str, Any]] = []
        sample_task_by_mode = {
            SPEED_MODE_AUTO: "long_explanation",
            SPEED_MODE_HIGH: "coding",
            SPEED_MODE_MEDIUM: "fast_qa",
            SPEED_MODE_LOW: "fast_qa",
        }
        for mode_id in SPEED_MODES:
            meta = SPEED_MODE_CATALOG[mode_id]
            best, _ranked = self.select_best_model(
                all_live_chat,
                speed_mode=mode_id,
                task_type=sample_task_by_mode[mode_id],
            )
            rec = None
            if best:
                rec = {
                    "id": best["id"],
                    "label": best.get("label") or best["id"],
                    "provider": best.get("provider"),
                    "provider_name": PROVIDER_DISPLAY_META.get(str(best.get("provider") or ""), {}).get("name", best.get("provider")),
                    "ttft_ms": best.get("ttft_ms"),
                    "avg_latency_ms": best.get("avg_latency_ms"),
                }
            speed_modes_payload.append({**meta, "recommended_model": rec})

        poll_catalog = [
            {
                "id": m["id"],
                "label": m.get("label") or m["id"],
                "owned_by": m.get("publisher") or "Pollinations",
                "provider": "pollinations",
                "tier": "image",
                "available": bool(m.get("available", True) and poll_status == "ready"),
                "configured": bool(self.pollinations.is_configured),
                "capabilities": ["image_generation"],
                "latency_profile": "fast",
                "description": m.get("description") or "Pollinations AI image generation model.",
            }
            for m in poll_models
        ]

        if groq_status == "ready" or self.groq.is_configured:
            primary_meta = {
                "id": self.settings.default_groq_model,
                "label": "GPT-OSS 120B" if "gpt-oss-120b" in self.settings.default_groq_model else self.settings.default_groq_model.split("/")[-1],
                "provider": "groq",
                "provider_name": "Groq",
                "purpose": "General conversation, reasoning, coding and research.",
                "configured": True,
            }
        elif sarvam_status == "ready" or self.sarvam.is_configured:
            primary_meta = {
                "id": self.settings.default_sarvam_model,
                "label": "Sarvam 105B",
                "provider": "sarvam",
                "provider_name": "Sarvam AI",
                "purpose": "General conversation, reasoning, coding and multilingual intelligence.",
                "configured": True,
            }
        elif poll_status == "ready" or self.pollinations.is_configured:
            primary_meta = {
                "id": self.settings.pollinations_vision_model,
                "label": "GPT-5.4 Nano",
                "provider": "pollinations",
                "provider_name": "Pollinations AI",
                "purpose": "General conversation, vision understanding and fallback inference.",
                "configured": True,
            }
        else:
            primary_meta = {
                "id": self.settings.default_groq_model,
                "label": "GPT-OSS 120B",
                "provider": "groq",
                "provider_name": "Groq",
                "purpose": "General conversation, reasoning, coding and research.",
                "configured": False,
            }

        return {
            "default_provider": "auto",
            "default_model": "aura-auto",
            "default_speed_mode": SPEED_MODE_AUTO,
            "primary_model": primary_meta,
            "auto_mode": {
                "id": "aura-auto",
                "label": "AURA Unified Intelligence",
                "description": (
                    "Automatic task classification and speed-aware model routing across "
                    "conversation, coding, reasoning, multilingual, vision, and image generation."
                ),
                "health": self.health.snapshot(),
            },
            "speed_modes": speed_modes_payload,
            "providers": [
                {
                    "id": "groq",
                    "name": PROVIDER_DISPLAY_META["groq"]["name"],
                    "role": PROVIDER_DISPLAY_META["groq"]["role"],
                    "configured": bool(self.groq.is_configured),
                    "status": groq_status,
                    "default_model": self.settings.default_groq_model,
                    "models": enriched_groq,
                    "error": groq_err,
                },
                {
                    "id": "sarvam",
                    "name": PROVIDER_DISPLAY_META["sarvam"]["name"],
                    "role": PROVIDER_DISPLAY_META["sarvam"]["role"],
                    "configured": bool(self.sarvam.is_configured),
                    "status": sarvam_status,
                    "default_model": self.settings.default_sarvam_model,
                    "models": enriched_sarvam,
                    "error": sarvam_err,
                },
                {
                    "id": "pollinations",
                    "name": PROVIDER_DISPLAY_META["pollinations"]["name"],
                    "role": PROVIDER_DISPLAY_META["pollinations"]["role"],
                    "configured": bool(self.pollinations.is_configured),
                    "status": poll_status,
                    "default_model": self.settings.default_pollinations_model,
                    "models": poll_catalog,
                    "error": poll_err,
                },
                {
                    "id": "jina",
                    "name": PROVIDER_DISPLAY_META["jina"]["name"],
                    "role": PROVIDER_DISPLAY_META["jina"]["role"],
                    "configured": bool(self.settings.is_jina_configured),
                    "status": "ready" if self.settings.is_jina_configured else "not_configured",
                    "default_model": None,
                    "models": [],
                    "error": None,
                },
            ],
        }
