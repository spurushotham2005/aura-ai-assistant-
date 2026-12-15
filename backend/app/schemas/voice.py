"""Pydantic schemas for Sarvam Voice AI (Saaras v4 STT, Bulbul TTS, Streaming WS, and Language ID)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class VoiceLanguageInfo(BaseModel):
    code: str
    label: str
    stt: bool = True
    tts: bool = True
    native_v4: bool = True
    note: str | None = None


class VoiceSpeakerInfo(BaseModel):
    id: str
    label: str
    language: str
    language_label: str = ""
    model: str = "bulbul:v4-flash"
    style: str = "conversational"
    gender: str | None = None


class VoiceCapabilitiesResponse(BaseModel):
    sarvam_configured: bool
    stt_model: str
    tts_model: str
    v3_tts_model: str = "bulbul:v3"
    lid_supported: bool = True
    realtime_stt_ws_path: str = "/api/voice/ws/stt"
    streaming_tts_ws_path: str = "/api/voice/ws/tts"
    languages: list[VoiceLanguageInfo]
    speakers: list[VoiceSpeakerInfo]


class VoiceTranscribeResponse(BaseModel):
    transcript: str
    language_code: str
    model: str
    mode: str
    request_id: str | None = None
    latency_ms: int | None = None


class VoiceSpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=6000)
    language_code: str = Field(default="en-IN", max_length=24)
    speaker: str | None = Field(default=None, max_length=80)
    auto_detect_language: bool = True
    pace: float = Field(default=1.0, ge=0.5, le=2.0)
    pitch: float = Field(default=0.0, ge=-0.5, le=0.5)
    loudness: float = Field(default=1.0, ge=0.2, le=2.5)
    output_format: str = Field(default="wav", max_length=16)


class VoiceSpeakResponse(BaseModel):
    audio_base64: str
    mime_type: str = "audio/wav"
    language_code: str
    speaker: str
    model: str
    request_id: str | None = None
    compatibility_note: str | None = None


class VoiceDetectLanguageRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)


class VoiceDetectLanguageResponse(BaseModel):
    language_code: str
    script_code: str | None = None
    supported_tts: bool = True
    request_id: str | None = None


class VoiceWsTicketRequest(BaseModel):
    purpose: Literal["stt", "tts"] = "stt"


class VoiceWsTicketResponse(BaseModel):
    ticket: str
    purpose: Literal["stt", "tts"]
    expires_in: int = 30
    sarvam_configured: bool = True
