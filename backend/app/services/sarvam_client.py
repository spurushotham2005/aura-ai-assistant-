"""Async Sarvam AI client for Chat Completions, Saaras v4 STT, Bulbul v4 Flash TTS, and Language ID."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.core.config import Settings
from app.core.exceptions import (
    SarvamNotConfiguredError,
    SarvamRateLimitError,
    SarvamUpstreamError,
    sanitize_error_message,
)
from app.services.audio_utils import prepare_sarvam_stt_audio
from app.services.groq_client import StreamToken
from app.services.token_manager import compact_messages, compute_token_budget

logger = logging.getLogger("aura.sarvam")

SARVAM_MODELS_ENDPOINT = "https://api.sarvam.ai/v1/models"
SARVAM_CHAT_ENDPOINT = "https://api.sarvam.ai/v1/chat/completions"
SARVAM_STT_ENDPOINT = "https://api.sarvam.ai/speech-to-text"
SARVAM_TTS_ENDPOINT = "https://api.sarvam.ai/text-to-speech"
SARVAM_LID_ENDPOINT = "https://api.sarvam.ai/text-lid"
SARVAM_STT_WS_ENDPOINT = "wss://api.sarvam.ai/speech-to-text/ws"
SARVAM_TTS_WS_ENDPOINT = "wss://api.sarvam.ai/text-to-speech/ws"

MAX_RETRIES = 2

CURATED_SARVAM_MODELS: list[dict[str, Any]] = [
    {
        "id": "sarvam-105b",
        "label": "Sarvam 105B",
        "owned_by": "Sarvam AI",
        "provider": "sarvam",
        "tier": "reasoning",
        "capabilities": ["reasoning", "indic", "multilingual", "coding", "research"],
        "latency_profile": "balanced",
        "description": "Flagship Sarvam model built for deep reasoning, Indian languages, and complex tasks.",
    },
    {
        "id": "sarvam-105b-conversations",
        "label": "Sarvam 105B Conversations",
        "owned_by": "Sarvam AI",
        "provider": "sarvam",
        "tier": "fast",
        "capabilities": ["indic", "multilingual", "fast", "voice", "general"],
        "latency_profile": "fast",
        "description": "Conversational Sarvam variant tuned for low-latency bilingual and Indic voice dialogue.",
    },
]

_SARVAM_METADATA_BY_ID: dict[str, dict[str, Any]] = {
    item["id"]: dict(item) for item in CURATED_SARVAM_MODELS
}

BULBUL_V4_NATIVE_LANGUAGES: frozenset[str] = frozenset(
    {"en-IN", "hi-IN", "gu-IN", "te-IN", "ta-IN", "kn-IN", "mr-IN", "bn-IN", "pa-IN"}
)

SARVAM_SUPPORTED_LANGUAGES: list[dict[str, Any]] = [
    {"code": "en-IN", "label": "English (India)", "stt": True, "tts": True, "native_v4": True, "note": None},
    {"code": "hi-IN", "label": "Hindi (हिन्दी)", "stt": True, "tts": True, "native_v4": True, "note": None},
    {"code": "gu-IN", "label": "Gujarati (ગુજરાતી)", "stt": True, "tts": True, "native_v4": True, "note": None},
    {"code": "te-IN", "label": "Telugu (తెలుగు)", "stt": True, "tts": True, "native_v4": True, "note": None},
    {"code": "ta-IN", "label": "Tamil (தமிழ்)", "stt": True, "tts": True, "native_v4": True, "note": None},
    {"code": "kn-IN", "label": "Kannada (ಕನ್ನಡ)", "stt": True, "tts": True, "native_v4": True, "note": None},
    {"code": "mr-IN", "label": "Marathi (मराठी)", "stt": True, "tts": True, "native_v4": True, "note": None},
    {"code": "bn-IN", "label": "Bengali (বাংলা)", "stt": True, "tts": True, "native_v4": True, "note": None},
    {"code": "pa-IN", "label": "Punjabi (ਪੰਜਾਬੀ)", "stt": True, "tts": True, "native_v4": True, "note": None},
    {
        "code": "ml-IN",
        "label": "Malayalam (മലയാളം)",
        "stt": True,
        "tts": True,
        "native_v4": False,
        "note": "Uses Bulbul v3 native speaker when Auto-match is selected (no dedicated Bulbul v4 Flash ml-IN voice).",
    },
    {
        "code": "od-IN",
        "label": "Odia (ଓଡ଼ିଆ)",
        "stt": True,
        "tts": True,
        "native_v4": False,
        "note": "Uses Bulbul v3 native speaker when Auto-match is selected (no dedicated Bulbul v4 Flash od-IN voice).",
    },
]

SARVAM_SUPPORTED_LANG_CODES = {item["code"] for item in SARVAM_SUPPORTED_LANGUAGES}

# Exact live catalog returned by Sarvam's /text-to-speech endpoint for bulbul:v4-flash
VERIFIED_BULBUL_V4_SPEAKERS: frozenset[str] = frozenset(
    {
        "aayan_hi_conversational", "amit_hi_conversational", "ashutosh_hi_conversational",
        "kabir_hi_conversational", "kavya_hi_conversational", "manan_hi_conversational",
        "rahul_hi_conversational", "sumit_hi_conversational", "kangkana_as_conversational",
        "mouchumi_as_conversational", "arnab_bn_conversation", "roopa_bn_conversational",
        "aditi_en_stories", "aparna_en_companion", "aparna_en_edtech", "ashwin_en_sports",
        "ashwin_en_sports_energetic", "chandrika_en_stories", "dev_en_recovery",
        "dev_en_conversational", "deven_en_conversation", "ishita_en_customer",
        "ishita_en_medical", "ishita_en_numbers", "ishita_en_social", "ishita_en_stories",
        "kalpit_en_edtech", "nachiket_en_ads", "neha_en_customer", "neha_en_latenight",
        "nupur_en_kids", "ojas_en_social", "ritu_en_edtech", "ritu_en_latenight",
        "ritu_en_medical", "ritu_en_reels", "rohan_en_recovery", "roopa_en_conversational",
        "rustom_en_suspense", "sanchita_en_companion", "sanchita_en_insurance",
        "sanchita_en_recovery", "sanchita_en_market", "sanchita_en_social",
        "shabana_en_edtech", "shalini_en_companion", "shalini_en_customer",
        "shubh_en_narration", "shubh_en_numbers", "shubh_en_ads", "shubh_en_recovery",
        "shubh_en_audiobook", "shubh_en_narration_gentle", "shubh_en_sports",
        "simran_en_narration", "simran_en_automobile", "simran_en_conversation",
        "simran_en_customer", "simran_en_edtech", "simran_en_edtech_bot", "simran_en_sales",
        "simran_en_recovery", "simran_en_ads", "simran_en_therapist", "sunny_en_social",
        "varun_en_ads", "varun_en_suspense", "zarina_en_conversation", "ishita_enhi_companion",
        "ishita_enhi_customer", "ishita_enhi_customer_expressive", "sanchita_enhi_companion",
        "shalini_enhi_companion", "shalini_enhi_customer", "shubh_enhi_companion",
        "shubh_enhi_ads", "shubh_enhi_banking", "simran_enhi_companion",
        "simran_enhi_customer", "simran_enhi_banking_expressive", "sunny_enhi_customer",
        "bhavik_gu_conversation", "pooja_gu_conversational", "pooja_gu_customer",
        "aditya_hi_conversational", "aditya_hi_sales", "anand_hi_documentary",
        "anand_hi_news", "aparna_hi_customer", "aparna_hi_kyc", "ashok_hi_character",
        "ashok_hi_news", "chhavi_hi_kids", "ishita_hi_ads", "ishita_hi_edtech",
        "ishita_hi_banking", "ishita_hi_ads_informal", "ishita_hi_devotional",
        "ishita_hi_numbers", "ishita_hi_social", "kunal_hi_kids", "mahesh_hi_documentary",
        "mani_hi_devotional", "mani_hi_conversational", "mohit_hi_conversational",
        "nachiket_hi_devotional", "priya_hi_recovery", "ratan_hi_latenight",
        "ratan_hi_customer_expressive", "ratan_hi_documentary", "ratan_hi_devotional",
        "ratan_hi_recovery", "ratan_hi_social", "ratan_hi_sports", "ratan_hi_latenight_warm",
        "rehan_hi_social", "ritu_hi_customer_utility", "ritu_hi_kids", "ritu_hi_conversation",
        "ritu_hi_customer", "ritu_hi_edtech", "ritu_hi_ads_formal", "ritu_hi_banking",
        "ritu_hi_ads_informal", "ritu_hi_insurance", "ritu_hi_edtech_bot", "ritu_hi_medical",
        "ritu_hi_sales", "ritu_hi_reels", "ritu_hi_social", "ritu_hi_customer_warm",
        "ritu_hi_social_lively", "roopa_hi_companion", "roopa_hi_narration",
        "roopa_hi_recovery", "roopa_hi_market", "roopa_hi_conversational",
        "sanchita_hi_assistant", "sanchita_hi_edtech", "sanchita_hi_banking",
        "sanchita_hi_feedback", "sanchita_hi_ads_formal", "sanchita_hi_ads_informal",
        "sanchita_hi_interview", "sanchita_hi_romantic", "sanchita_hi_market",
        "sanchita_hi_social", "sanchita_hi_kyc", "sarika_hi_conversation",
        "shalini_hi_companion", "shalini_hi_social", "shreya_hi_conversational",
        "shreya_hi_news", "shruti_hi_edtech", "shubh_hi_customer", "shubh_hi_ecomm",
        "shubh_hi_stories_mixed", "shubh_hi_devotional", "shubh_hi_ads", "shubh_hi_recovery",
        "shubh_hi_stories_dramatic", "simran_hi_assistant", "simran_hi_narration",
        "simran_hi_automobile", "simran_hi_conversation", "simran_hi_news_breaking",
        "simran_hi_social_energetic", "simran_hi_social_excited", "simran_hi_latenight",
        "simran_hi_news", "simran_hi_recovery", "simran_hi_sales", "suchitra_hi_ecomm",
        "suhani_hi_social", "sunny_hi_ads", "sunny_hi_reels", "tarun_hi_conversational",
        "tarun_hi_sales", "chaitra_hi_customer", "shilpa_hi_narration", "tanya_hi_narration",
        "chaitra_kn_conversation", "chaitra_kn_narration", "chetan_kn_conversation",
        "suchitra_kn_narration", "ishita_mr_conversational", "mrunal_mr_narration",
        "neha_mr_narration", "nilesh_mr_conversation", "ritu_mr_insurance",
        "ritu_mr_narration", "rupali_mr_stories", "soham_mr_narration",
        "anand_pa_conversation", "anand_pa_customer", "harpreet_pa_narration",
        "jaspal_pa_banking", "gokul_ta_narration", "aravind_ta_ads", "aravind_ta_suspense",
        "vijay_ta_narration", "kavitha_te_conversation", "kavitha_te_narration",
        "pooja_te_conversation", "tarun_te_narration", "amelia_en_conversational",
        "sophia_en_conversational", "bimal_bn_suspense", "girish_en_documentary",
        "girish_en_devotional", "payal_en_edtech", "sarang_en_narration", "aarti_hi_customer",
        "advait_hi_character", "aryaman_hi_ads", "chirag_hi_social", "girish_hi_devotional",
        "mukul_hi_ads", "mukul_hi_suspense", "suman_hi_companion", "vaibhav_hi_social",
        "vandana_hi_ecomm", "vipul_hi_social", "mukul_mr_stories",
    }
)

VERIFIED_BULBUL_V3_SPEAKERS: frozenset[str] = frozenset(
    {
        "shubh", "aditya", "rahul", "rohan", "amit", "dev", "ratan", "varun", "manan",
        "sumit", "kabir", "aayan", "ashutosh", "advait", "anand", "tarun", "sunny",
        "mani", "gokul", "vijay", "mohit", "rehan", "soham", "ritu", "priya", "neha",
        "pooja", "simran", "kavya", "ishita", "shreya", "roopa", "tanya", "shruti",
        "suhani", "kavitha", "rupali",
    }
)

CURATED_SARVAM_VOICES: list[dict[str, str]] = [
    {"id": "simran_en_conversation", "label": "Simran (Female) · English (Conversational)", "language": "en-IN", "language_label": "English (India)", "model": "bulbul:v4-flash", "style": "conversational", "gender": "female"},
    {"id": "amelia_en_conversational", "label": "Amelia (Female) · English (Natural)", "language": "en-IN", "language_label": "English (India)", "model": "bulbul:v4-flash", "style": "conversational", "gender": "female"},
    {"id": "sophia_en_conversational", "label": "Sophia (Female) · English (Warm)", "language": "en-IN", "language_label": "English (India)", "model": "bulbul:v4-flash", "style": "conversational", "gender": "female"},
    {"id": "dev_en_conversational", "label": "Dev (Male) · English (Clear)", "language": "en-IN", "language_label": "English (India)", "model": "bulbul:v4-flash", "style": "conversational", "gender": "male"},
    {"id": "shubh_en_narration", "label": "Shubh (Male) · English (Calm Narration)", "language": "en-IN", "language_label": "English (India)", "model": "bulbul:v4-flash", "style": "narration", "gender": "male"},
    {"id": "shubh_enhi_companion", "label": "Shubh (Male) · Hinglish Companion (EN/HI)", "language": "enhi", "language_label": "English + Hindi", "model": "bulbul:v4-flash", "style": "companion", "gender": "male"},
    {"id": "ishita_enhi_companion", "label": "Ishita (Female) · Hinglish Companion (EN/HI)", "language": "enhi", "language_label": "English + Hindi", "model": "bulbul:v4-flash", "style": "companion", "gender": "female"},
    {"id": "simran_enhi_companion", "label": "Simran (Female) · Hinglish Companion (EN/HI)", "language": "enhi", "language_label": "English + Hindi", "model": "bulbul:v4-flash", "style": "companion", "gender": "female"},
    {"id": "aayan_hi_conversational", "label": "Aayan (Male) · Hindi (Conversational)", "language": "hi-IN", "language_label": "Hindi", "model": "bulbul:v4-flash", "style": "conversational", "gender": "male"},
    {"id": "kavya_hi_conversational", "label": "Kavya (Female) · Hindi (Conversational)", "language": "hi-IN", "language_label": "Hindi", "model": "bulbul:v4-flash", "style": "conversational", "gender": "female"},
    {"id": "aditya_hi_conversational", "label": "Aditya (Male) · Hindi (Clear)", "language": "hi-IN", "language_label": "Hindi", "model": "bulbul:v4-flash", "style": "conversational", "gender": "male"},
    {"id": "shreya_hi_conversational", "label": "Shreya (Female) · Hindi (Expressive)", "language": "hi-IN", "language_label": "Hindi", "model": "bulbul:v4-flash", "style": "conversational", "gender": "female"},
    {"id": "pooja_gu_conversational", "label": "Pooja (Female) · Gujarati (Conversational)", "language": "gu-IN", "language_label": "Gujarati", "model": "bulbul:v4-flash", "style": "conversational", "gender": "female"},
    {"id": "bhavik_gu_conversation", "label": "Bhavik (Male) · Gujarati (Natural)", "language": "gu-IN", "language_label": "Gujarati", "model": "bulbul:v4-flash", "style": "conversational", "gender": "male"},
    {"id": "kavitha_te_conversation", "label": "Kavitha (Female) · Telugu (Conversational)", "language": "te-IN", "language_label": "Telugu", "model": "bulbul:v4-flash", "style": "conversational", "gender": "female"},
    {"id": "tarun_te_narration", "label": "Tarun (Male) · Telugu (Calm Narration)", "language": "te-IN", "language_label": "Telugu", "model": "bulbul:v4-flash", "style": "narration", "gender": "male"},
    {"id": "gokul_ta_narration", "label": "Gokul (Male) · Tamil (Expressive)", "language": "ta-IN", "language_label": "Tamil", "model": "bulbul:v4-flash", "style": "narration", "gender": "male"},
    {"id": "vijay_ta_narration", "label": "Vijay (Male) · Tamil (Natural)", "language": "ta-IN", "language_label": "Tamil", "model": "bulbul:v4-flash", "style": "narration", "gender": "male"},
    {"id": "chaitra_kn_conversation", "label": "Chaitra (Female) · Kannada (Conversational)", "language": "kn-IN", "language_label": "Kannada", "model": "bulbul:v4-flash", "style": "conversational", "gender": "female"},
    {"id": "chetan_kn_conversation", "label": "Chetan (Male) · Kannada (Natural)", "language": "kn-IN", "language_label": "Kannada", "model": "bulbul:v4-flash", "style": "conversational", "gender": "male"},
    {"id": "ishita_mr_conversational", "label": "Ishita (Female) · Marathi (Conversational)", "language": "mr-IN", "language_label": "Marathi", "model": "bulbul:v4-flash", "style": "conversational", "gender": "female"},
    {"id": "nilesh_mr_conversation", "label": "Nilesh (Male) · Marathi (Natural)", "language": "mr-IN", "language_label": "Marathi", "model": "bulbul:v4-flash", "style": "conversational", "gender": "male"},
    {"id": "arnab_bn_conversation", "label": "Arnab (Male) · Bengali (Conversational)", "language": "bn-IN", "language_label": "Bengali", "model": "bulbul:v4-flash", "style": "conversational", "gender": "male"},
    {"id": "roopa_bn_conversational", "label": "Roopa (Female) · Bengali (Warm)", "language": "bn-IN", "language_label": "Bengali", "model": "bulbul:v4-flash", "style": "conversational", "gender": "female"},
    {"id": "anand_pa_conversation", "label": "Anand (Male) · Punjabi (Conversational)", "language": "pa-IN", "language_label": "Punjabi", "model": "bulbul:v4-flash", "style": "conversational", "gender": "male"},
    {"id": "harpreet_pa_narration", "label": "Harpreet · Punjabi (Calm Narration)", "language": "pa-IN", "language_label": "Punjabi", "model": "bulbul:v4-flash", "style": "narration", "gender": "neutral"},
    {"id": "shubh", "label": "Shubh (Male) · Bulbul v3 (Malayalam / Odia)", "language": "ml-IN", "language_label": "Malayalam / Odia (v3)", "model": "bulbul:v3", "style": "classic", "gender": "male"},
    {"id": "priya", "label": "Priya (Female) · Bulbul v3 (Malayalam / Odia)", "language": "od-IN", "language_label": "Odia / Malayalam (v3)", "model": "bulbul:v3", "style": "classic", "gender": "female"},
]

_DEFAULT_SPEAKER_BY_LANG: dict[str, str] = {
    "en-IN": "simran_en_conversation",
    "hi-IN": "aayan_hi_conversational",
    "gu-IN": "pooja_gu_conversational",
    "te-IN": "kavitha_te_conversation",
    "ta-IN": "gokul_ta_narration",
    "kn-IN": "chaitra_kn_conversation",
    "mr-IN": "ishita_mr_conversational",
    "bn-IN": "arnab_bn_conversation",
    "pa-IN": "anand_pa_conversation",
    "ml-IN": "shubh",
    "od-IN": "shubh",
}

_SPEAKER_TAG_TO_LANGS: dict[str, set[str]] = {
    "en": {"en-IN"},
    "enhi": {"en-IN", "hi-IN"},
    "hi": {"hi-IN"},
    "gu": {"gu-IN"},
    "te": {"te-IN"},
    "ta": {"ta-IN"},
    "kn": {"kn-IN"},
    "mr": {"mr-IN"},
    "bn": {"bn-IN"},
    "pa": {"pa-IN"},
    "as": {"bn-IN"},
}

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _strip_json_fences(raw: str) -> str:
    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        cleaned = _JSON_FENCE_RE.sub("", cleaned).strip()
    return cleaned


def normalize_sarvam_language(language_code: str | None, *, fallback: str = "en-IN") -> str:
    """Map generic language tags (e.g. 'en-US', 'hi', 'gu') onto supported Sarvam BCP-47 codes."""
    raw = (language_code or "").strip()
    if not raw or raw.lower() == "auto":
        return fallback
    if raw in SARVAM_SUPPORTED_LANG_CODES:
        return raw
    prefix = raw.split("-", 1)[0].lower()
    prefix_map = {
        "en": "en-IN",
        "hi": "hi-IN",
        "gu": "gu-IN",
        "te": "te-IN",
        "ta": "ta-IN",
        "kn": "kn-IN",
        "mr": "mr-IN",
        "bn": "bn-IN",
        "pa": "pa-IN",
        "ml": "ml-IN",
        "or": "od-IN",
        "od": "od-IN",
    }
    return prefix_map.get(prefix, fallback)


def pick_speaker_for_language(language_code: str, requested_speaker: str | None = None) -> str:
    """Resolve explicit speaker ID or auto-select a matching Bulbul v4 Flash speaker for the language."""
    clean = (requested_speaker or "").strip()
    if clean and clean.lower() != "auto":
        return clean
    return _DEFAULT_SPEAKER_BY_LANG.get(language_code, "simran_en_conversation")


def _extract_sarvam_error(response: httpx.Response) -> str:
    msg = f"HTTP {response.status_code}"
    try:
        payload = response.json()
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict) and err.get("message"):
                msg = str(err["message"])
            elif payload.get("detail"):
                msg = str(payload["detail"])
            elif payload.get("message"):
                msg = str(payload["message"])
    except Exception:
        if response.text:
            msg = response.text[:240]
    return sanitize_error_message(msg)


class SarvamClientService:
    """Async client for Sarvam AI Chat (sarvam-105b), STT (saaras:v4), TTS (bulbul:v4-flash), and LID."""

    provider_id = "sarvam"

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._last_live_error: str | None = None
        self._http: httpx.AsyncClient | None = None
        self._cached_models: list[dict[str, Any]] | None = None
        self._models_cached_at: float = 0.0

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            timeout = httpx.Timeout(self._settings.sarvam_timeout_seconds)
            limits = httpx.Limits(max_keepalive_connections=12, max_connections=24)
            self._http = httpx.AsyncClient(
                timeout=timeout,
                limits=limits,
                transport=self._transport,
            )
        return self._http

    @property
    def is_configured(self) -> bool:
        return self._settings.is_sarvam_configured

    @property
    def last_live_error(self) -> str | None:
        return self._last_live_error

    async def close(self) -> None:
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()
        self._http = None

    def ws_auth_headers(self) -> dict[str, str]:
        return {"Api-Subscription-Key": self._settings.sarvam_api_key}

    def build_stt_ws_url(
        self,
        *,
        language_code: str = "unknown",
        mode: str = "transcribe",
        high_vad_sensitivity: bool = True,
        vad_signals: bool = True,
        sample_rate: int = 16000,
    ) -> str:
        from urllib.parse import urlencode

        valid_mode = mode if mode in ("transcribe", "translate", "verbatim", "translit", "codemix") else "transcribe"
        lang_param = (
            "unknown"
            if not language_code or language_code.lower() in ("auto", "unknown")
            else normalize_sarvam_language(language_code, fallback="unknown")
        )
        qs = urlencode(
            {
                "model": self._settings.sarvam_stt_model,
                "language-code": lang_param,
                "mode": valid_mode,
                "vad_signals": "true" if vad_signals else "false",
                "high_vad_sensitivity": "true" if high_vad_sensitivity else "false",
                "flush_signal": "true",
                "input_audio_codec": "pcm_s16le",
                "sample_rate": str(sample_rate),
            }
        )
        return f"{SARVAM_STT_WS_ENDPOINT}?{qs}"

    def build_tts_ws_url(self, *, model: str | None = None, send_completion_event: bool = True) -> str:
        resolved_model = model or self._settings.sarvam_tts_model
        suffix = "&send_completion_event=true" if send_completion_event else ""
        return f"{SARVAM_TTS_WS_ENDPOINT}?model={resolved_model}{suffix}"

    def resolve_tts_voice_and_model(
        self,
        *,
        language_code: str = "en-IN",
        speaker: str | None = None,
    ) -> tuple[str, str, str, str | None]:
        """Validate voice + language compatibility and return (model, speaker, target_lang, compatibility_note)."""
        target_lang = normalize_sarvam_language(language_code, fallback="en-IN")
        requested = (speaker or "").strip()

        if not requested or requested.lower() == "auto":
            chosen = pick_speaker_for_language(target_lang, None)
            if target_lang in ("ml-IN", "od-IN"):
                return (
                    self._settings.sarvam_v3_tts_model,
                    chosen,
                    target_lang,
                    f"Using Sarvam Bulbul v3 native speaker ('{chosen}') for {target_lang}, as Bulbul v4 Flash does not include dedicated {target_lang} personas.",
                )
            return self._settings.sarvam_tts_model, chosen, target_lang, None

        if requested in VERIFIED_BULBUL_V3_SPEAKERS:
            note = None
            if target_lang in BULBUL_V4_NATIVE_LANGUAGES:
                note = f"Using classic Bulbul v3 voice '{requested}'. For expressive v4 speech, choose a Bulbul v4 Flash voice."
            return self._settings.sarvam_v3_tts_model, requested, target_lang, note

        if requested not in VERIFIED_BULBUL_V4_SPEAKERS:
            suggested = _DEFAULT_SPEAKER_BY_LANG.get(target_lang, "simran_en_conversation")
            raise SarvamUpstreamError(
                f"Voice '{requested}' is not available on Sarvam Bulbul v4 Flash. Please select a compatible voice such as '{suggested}'.",
                status_code=400,
                code="UNSUPPORTED_VOICE",
            )

        # Check language alignment for bulbul:v4-flash persona IDs (<name>_<tag>_<style>)
        parts = requested.split("_")
        lang_tag = parts[1].lower() if len(parts) >= 2 else ""
        compatible_langs = _SPEAKER_TAG_TO_LANGS.get(lang_tag)
        note: str | None = None
        if target_lang in ("ml-IN", "od-IN"):
            note = (
                f"Selected voice '{requested}' is tuned for {lang_tag or 'another language'}; "
                f"for dedicated {target_lang} synthesis, switch voice to 'Auto-match' or a Bulbul v3 speaker."
            )
        elif compatible_langs and target_lang not in compatible_langs:
            note = (
                f"Selected voice '{requested}' is tuned for {', '.join(sorted(compatible_langs))}, "
                f"while current language is {target_lang}. Switch Voice to Auto-match or a {target_lang} persona if pronunciation sounds accented."
            )

        return self._settings.sarvam_tts_model, requested, target_lang, note

    def _auth_headers(self, *, json_body: bool = True) -> dict[str, str]:
        headers = {"api-subscription-key": self._settings.sarvam_api_key}
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _raise_for_http_error(self, response: httpx.Response, *, context_label: str) -> None:
        detail = _extract_sarvam_error(response)
        self._last_live_error = detail
        if response.status_code in (401, 403):
            raise SarvamUpstreamError(
                f"Sarvam AI rejected SARVAM_API_KEY ({detail}). Please verify SARVAM_API_KEY in your backend .env file.",
                status_code=response.status_code,
                code="SARVAM_AUTH_ERROR",
            )
        if response.status_code == 402:
            raise SarvamUpstreamError(
                f"Sarvam AI insufficient credits or quota exhausted ({detail}).",
                status_code=402,
                code="SARVAM_INSUFFICIENT_CREDITS",
            )
        if response.status_code == 429:
            raise SarvamRateLimitError(
                f"Sarvam AI rate limit reached ({detail}). Please wait briefly and try again."
            )
        raise SarvamUpstreamError(
            f"{context_label} failed ({detail}).",
            status_code=502 if response.status_code >= 500 else response.status_code,
        )

    async def _post_with_retry(
        self,
        url: str,
        *,
        context_label: str,
        json_payload: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        feature_name: str = "Sarvam AI",
    ) -> dict[str, Any]:
        if not self.is_configured:
            raise SarvamNotConfiguredError(feature_name)

        headers = self._auth_headers(json_body=json_payload is not None)
        client = self._get_http_client()

        for attempt in range(MAX_RETRIES + 1):
            try:
                response = await client.post(
                    url,
                    headers=headers,
                    json=json_payload,
                    data=data,
                    files=files,
                )
            except httpx.TimeoutException as exc:
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(0.7 * (attempt + 1))
                    continue
                raise SarvamUpstreamError(
                    f"{context_label} timed out waiting for Sarvam AI. Please retry shortly.",
                    status_code=504,
                ) from exc
            except httpx.HTTPError as exc:
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(0.7 * (attempt + 1))
                    continue
                raise SarvamUpstreamError(
                    f"{context_label} network error: {sanitize_error_message(str(exc))}",
                    status_code=502,
                ) from exc

            if response.status_code == 429 or response.status_code >= 500:
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(0.8 * (2 ** attempt))
                    continue
                self._raise_for_http_error(response, context_label=context_label)

            if response.status_code >= 400:
                self._raise_for_http_error(response, context_label=context_label)

            self._last_live_error = None
            try:
                parsed = response.json()
            except ValueError as exc:
                raise SarvamUpstreamError(
                    f"{context_label} returned invalid non-JSON response.",
                    status_code=502,
                ) from exc
            if not isinstance(parsed, dict):
                raise SarvamUpstreamError(f"{context_label} returned malformed payload.", status_code=502)
            return parsed

        raise SarvamUpstreamError(f"{context_label} failed after retries.", status_code=502)

    async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Discover live verified Sarvam chat models from /v1/models with credential gating."""
        if not self.is_configured:
            return []

        now = time.monotonic()
        if not force_refresh and self._cached_models is not None and (now - self._models_cached_at) < 300:
            return [dict(m) for m in self._cached_models]

        client = self._get_http_client()
        try:
            response = await client.get(
                SARVAM_MODELS_ENDPOINT,
                headers={"api-subscription-key": self._settings.sarvam_api_key},
                timeout=min(self._settings.sarvam_timeout_seconds, 8.0),
            )
            if response.status_code in (401, 403):
                self._last_live_error = "Invalid Sarvam API subscription key."
                self._cached_models = []
                self._models_cached_at = now
                return []
            if response.status_code == 200:
                payload = response.json()
                raw_data = payload.get("data") if isinstance(payload, dict) else []
                discovered: list[dict[str, Any]] = []
                for item in raw_data or []:
                    if not isinstance(item, dict):
                        continue
                    model_id = str(item.get("id") or "").strip()
                    if not model_id:
                        continue
                    known = _SARVAM_METADATA_BY_ID.get(model_id, {})
                    discovered.append(
                        {
                            "id": model_id,
                            "label": known.get("label") or model_id.replace("-", " ").title(),
                            "owned_by": known.get("owned_by") or "Sarvam AI",
                            "provider": "sarvam",
                            "tier": known.get("tier")
                            or ("fast" if "conversation" in model_id else "reasoning"),
                            "available": True,
                            "configured": True,
                            "context_window": known.get("context_window"),
                            "capabilities": list(
                                known.get("capabilities") or ["indic", "multilingual"]
                            ),
                            "latency_profile": known.get("latency_profile")
                            or ("fast" if "conversation" in model_id else "balanced"),
                            "description": known.get("description")
                            or "Live Sarvam AI conversational model.",
                        }
                    )
                if discovered:
                    discovered.sort(
                        key=lambda m: (
                            0 if m["id"] == self._settings.default_sarvam_model else 1,
                            m["id"],
                        )
                    )
                    self._last_live_error = None
                    self._cached_models = discovered
                    self._models_cached_at = now
                    return [dict(m) for m in discovered]
        except Exception as exc:
            logger.debug("Sarvam /v1/models lookup skipped/fallback: %s", sanitize_error_message(str(exc)))
            if self._cached_models:
                return [dict(m) for m in self._cached_models]

        return [
            {**m, "available": True, "configured": True}
            for m in CURATED_SARVAM_MODELS
        ]

    def _prepare_chat_payload(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None,
        temperature: float,
        max_tokens: int,
        stream: bool,
    ) -> dict[str, Any]:
        resolved = (
            model
            if (model and str(model).strip().lower().startswith("sarvam-"))
            else self._settings.default_sarvam_model
        )
        # Migrate legacy deprecated aliases automatically to active flagship model
        if resolved in ("sarvam-30b", "sarvam-m"):
            resolved = self._settings.default_sarvam_model

        budget = compute_token_budget(self._settings, requested_max_tokens=max_tokens)
        fitted = compact_messages(messages, max(budget.max_input_tokens, 6000))

        # sarvam-105b emits internal reasoning_content tokens out of max_tokens before final content;
        # keep enough headroom so reasoning + complete response always fit cleanly.
        min_tokens = 2800 if resolved == "sarvam-105b" else 350
        effective_max = max(min_tokens, min(6144, max_tokens or budget.max_completion_tokens))

        payload: dict[str, Any] = {
            "model": resolved,
            "messages": fitted,
            "temperature": round(max(0.0, min(1.0, float(temperature))), 3),
            "max_tokens": effective_max,
            "stream": stream,
        }
        if resolved == "sarvam-105b":
            payload["reasoning_effort"] = "low"
        return payload

    async def complete_text(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.25,
        max_tokens: int = 900,
    ) -> str:
        """Execute a bounded non-streaming Sarvam chat completion."""
        payload = self._prepare_chat_payload(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
        )
        data = await self._post_with_retry(
            SARVAM_CHAT_ENDPOINT,
            context_label="Sarvam Chat",
            json_payload=payload,
            feature_name="Sarvam Chat",
        )
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return ""
        msg = choices[0].get("message") or {}
        content = str(msg.get("content") or "").strip()
        if not content and payload.get("model") == "sarvam-105b" and choices[0].get("finish_reason") == "length":
            retry_payload = dict(payload, model="sarvam-105b-conversations", max_tokens=max(1200, int(payload.get("max_tokens") or 1200)))
            retry_payload.pop("reasoning_effort", None)
            retry_data = await self._post_with_retry(
                SARVAM_CHAT_ENDPOINT,
                context_label="Sarvam Chat",
                json_payload=retry_payload,
                feature_name="Sarvam Chat",
            )
            r_choices = retry_data.get("choices") or []
            if r_choices and isinstance(r_choices[0], dict):
                content = str((r_choices[0].get("message") or {}).get("content") or "").strip()
        return content

    async def complete_json(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 600,
    ) -> str:
        """Execute a Sarvam completion expecting strict JSON output."""
        json_msgs = [dict(m) for m in messages]
        if json_msgs and json_msgs[0].get("role") == "system":
            json_msgs[0] = {
                "role": "system",
                "content": f"{json_msgs[0]['content']}\n\nReturn ONLY raw valid JSON without markdown fences.",
            }
        raw = await self.complete_text(
            messages=json_msgs,
            model=model,
            temperature=temperature,
            max_tokens=max(650, max_tokens),
        )
        return _strip_json_fences(raw)

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.5,
        max_tokens: int = 1600,
    ) -> AsyncIterator[StreamToken]:
        """Stream assistant text chunks from Sarvam's OpenAI-compatible SSE endpoint."""
        if not self.is_configured:
            raise SarvamNotConfiguredError("Sarvam Chat")

        payload = self._prepare_chat_payload(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
        )
        client = self._get_http_client()

        for attempt in range(MAX_RETRIES + 2):
            emitted_any = False
            prompt_tokens = 0
            completion_tokens = 0
            did_reasoning_fallback = payload.get("model") == "sarvam-105b-conversations" and "reasoning_effort" not in payload

            try:
                async with client.stream(
                    "POST",
                    SARVAM_CHAT_ENDPOINT,
                    headers=self._auth_headers(json_body=True),
                    json=payload,
                ) as response:
                        if response.status_code == 429 or response.status_code >= 500:
                            raw_body = (await response.aread()).decode("utf-8", errors="replace")
                            fake_resp = httpx.Response(response.status_code, text=raw_body)
                            if attempt < MAX_RETRIES:
                                await asyncio.sleep(0.8 * (2 ** attempt))
                                continue
                            self._raise_for_http_error(fake_resp, context_label="Sarvam Chat")

                        if response.status_code >= 400:
                            raw_body = (await response.aread()).decode("utf-8", errors="replace")
                            fake_resp = httpx.Response(response.status_code, text=raw_body)
                            self._raise_for_http_error(fake_resp, context_label="Sarvam Chat")

                        async for raw_line in response.aiter_lines():
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue

                            usage = chunk.get("usage")
                            if isinstance(usage, dict):
                                prompt_tokens = int(usage.get("prompt_tokens") or prompt_tokens)
                                completion_tokens = int(usage.get("completion_tokens") or completion_tokens)

                            choices = chunk.get("choices") or []
                            if not choices or not isinstance(choices[0], dict):
                                continue
                            delta = choices[0].get("delta") or {}
                            # Only stream user-facing content deltas, keeping internal reasoning hidden
                            delta_text = delta.get("content")
                            if isinstance(delta_text, str) and delta_text:
                                emitted_any = True
                                yield StreamToken(delta=delta_text)

                        if not emitted_any and payload.get("model") == "sarvam-105b" and not did_reasoning_fallback:
                            logger.warning(
                                "Sarvam %s completed without user content (reasoning budget hit); retrying direct conversational delivery",
                                payload.get("model"),
                            )
                            payload = dict(
                                payload,
                                model="sarvam-105b-conversations",
                                max_tokens=max(2400, int(payload.get("max_tokens") or 2400)),
                            )
                            payload.pop("reasoning_effort", None)
                            continue

                        self._last_live_error = None
                        yield StreamToken(
                            delta="",
                            prompt_tokens=prompt_tokens,
                            completion_tokens=completion_tokens,
                            is_final=True,
                        )
                        return

            except httpx.TimeoutException as exc:
                if not emitted_any and attempt < MAX_RETRIES:
                    await asyncio.sleep(0.7 * (attempt + 1))
                    continue
                raise SarvamUpstreamError(
                    "Sarvam Chat timed out waiting for a response. Please retry shortly.",
                    status_code=504,
                ) from exc
            except httpx.HTTPError as exc:
                if not emitted_any and attempt < MAX_RETRIES:
                    await asyncio.sleep(0.7 * (attempt + 1))
                    continue
                raise SarvamUpstreamError(
                    f"Sarvam Chat stream error: {sanitize_error_message(str(exc))}",
                    status_code=502,
                ) from exc

    async def identify_language(self, text: str) -> dict[str, Any]:
        """Detect language and script of text via Sarvam /text-lid."""
        cleaned = " ".join((text or "").strip().split())[:1000]
        if not cleaned:
            return {"language_code": "en-IN", "script_code": "Latn"}

        data = await self._post_with_retry(
            SARVAM_LID_ENDPOINT,
            context_label="Sarvam Language Detection",
            json_payload={"input": cleaned},
            feature_name="Sarvam Language Detection",
        )
        detected = str(data.get("language_code") or "en-IN").strip() or "en-IN"
        script = str(data.get("script_code") or "").strip() or None
        return {
            "language_code": detected,
            "script_code": script,
            "supported_tts": detected in SARVAM_SUPPORTED_LANG_CODES,
            "request_id": data.get("request_id"),
        }

    async def transcribe_audio(
        self,
        *,
        audio_bytes: bytes,
        filename: str = "recording.webm",
        content_type: str = "audio/webm",
        language_code: str = "unknown",
        mode: str = "transcribe",
    ) -> dict[str, Any]:
        """Transcribe microphone audio via Sarvam Saaras v4 with MIME normalization and safe transcoding."""
        prepared = prepare_sarvam_stt_audio(
            audio_bytes=audio_bytes,
            filename=filename,
            content_type=content_type,
        )

        valid_mode = mode if mode in ("transcribe", "translate", "verbatim", "translit", "codemix") else "transcribe"
        lang_param = (
            "unknown"
            if not language_code or language_code.lower() in ("auto", "unknown")
            else normalize_sarvam_language(language_code, fallback="unknown")
        )

        data = await self._post_with_retry(
            SARVAM_STT_ENDPOINT,
            context_label="Sarvam Speech-to-Text",
            data={
                "model": self._settings.sarvam_stt_model,
                "language_code": lang_param,
                "mode": valid_mode,
            },
            files={
                "file": (prepared.filename, prepared.audio_bytes, prepared.content_type),
            },
            feature_name="Sarvam Speech-to-Text (Saaras v4)",
        )
        return {
            "transcript": str(data.get("transcript") or "").strip(),
            "language_code": str(data.get("language_code") or lang_param),
            "model": self._settings.sarvam_stt_model,
            "mode": valid_mode,
            "request_id": data.get("request_id"),
        }

    async def synthesize_speech(
        self,
        *,
        text: str,
        language_code: str = "en-IN",
        speaker: str | None = None,
        pace: float = 1.0,
        pitch: float = 0.0,
        loudness: float = 1.0,
        output_format: str = "wav",
    ) -> dict[str, Any]:
        """Convert assistant text into natural audio via Sarvam Bulbul TTS with voice/prosody controls."""
        cleaned = " ".join((text or "").strip().split())
        if not cleaned:
            raise SarvamUpstreamError("Cannot synthesize empty text.", status_code=400, code="EMPTY_TTS_TEXT")

        bounded_text = cleaned[:2350]
        resolved_model, chosen_speaker, target_lang, compat_note = self.resolve_tts_voice_and_model(
            language_code=language_code,
            speaker=speaker,
        )

        safe_pace = round(max(0.5, min(2.0, float(pace))), 2)
        safe_pitch = round(max(-0.5, min(0.5, float(pitch))), 2)
        safe_loudness = round(max(0.2, min(2.5, float(loudness))), 2)
        codec = "mp3" if str(output_format).lower() == "mp3" else "wav"

        payload: dict[str, Any] = {
            "text": bounded_text,
            "target_language_code": target_lang,
            "model": resolved_model,
            "speaker": chosen_speaker,
            "pace": safe_pace,
            "loudness": safe_loudness,
            "enable_preprocessing": True,
        }
        if safe_pitch != 0.0:
            payload["pitch"] = safe_pitch
        if codec != "wav":
            payload["output_audio_codec"] = codec

        data = await self._post_with_retry(
            SARVAM_TTS_ENDPOINT,
            context_label="Sarvam Text-to-Speech",
            json_payload=payload,
            feature_name="Sarvam Text-to-Speech (Bulbul)",
        )
        audios = data.get("audios") or []
        if not isinstance(audios, list) or not audios or not audios[0]:
            raise SarvamUpstreamError("Sarvam TTS returned no playable audio data.", status_code=502)

        return {
            "audio_base64": str(audios[0]),
            "mime_type": "audio/mpeg" if codec == "mp3" else "audio/wav",
            "language_code": target_lang,
            "speaker": chosen_speaker,
            "model": resolved_model,
            "request_id": data.get("request_id"),
            "compatibility_note": compat_note,
        }
