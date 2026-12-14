"""Stage 8 unit & integration tests for Sarvam AI (Chat, STT, TTS, LID) and Claude removal."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import (
    SarvamRateLimitError,
    SarvamUpstreamError,
    UnsupportedProviderError,
    sanitize_error_message,
)
from app.main import create_app
from app.services.groq_client import GroqClientService, StreamToken
from app.services.provider_router import MultiProviderLLMService, infer_provider_from_model
from app.services.sarvam_client import SarvamClientService
from conftest import authenticate_test_client
from app.services.web_search import JinaSearchService


def _parse_sse_events(body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in body.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_name = ""
        data_line = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_line = line[len("data:") :].strip()
        if ev_name and data_line:
            events.append((ev_name, json.loads(data_line)))
    return events


class _StubSarvamService(SarvamClientService):
    """Deterministic Sarvam mock recording chat, TTS, STT, and LID interactions."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.chat_calls: list[dict[str, Any]] = []
        self.tts_calls: list[dict[str, Any]] = []
        self.stt_calls: list[dict[str, Any]] = []
        self.lid_calls: list[str] = []

    async def complete_text(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.25,
        max_tokens: int = 900,
    ) -> str:
        resolved = model or self._settings.default_sarvam_model
        self.chat_calls.append({"kind": "complete_text", "model": resolved, "messages": messages})
        return "Sarvam summary of sub-question findings."

    async def complete_json(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 600,
    ) -> str:
        resolved = model or self._settings.default_sarvam_model
        self.chat_calls.append({"kind": "complete_json", "model": resolved, "messages": messages})
        sys_prompt = (messages[0].get("content") or "").lower()
        if "extract concrete tasks" in sys_prompt:
            return '{"items": [{"kind": "task", "title": "Test Sarvam voice flow", "details": "Verify Gujarati & Hindi", "priority": "high", "due_at": null}]}'
        return '{"items": []}'

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.5,
        max_tokens: int = 1600,
    ) -> AsyncIterator[StreamToken]:
        resolved = model or self._settings.default_sarvam_model
        self.chat_calls.append({"kind": "stream_chat", "model": resolved, "messages": messages})
        user_text = messages[-1]["content"]
        if "synthesized from live sources" in messages[0]["content"].lower() or "research" in user_text.lower():
            text = "Sarvam AI and Jina Search delivered verified live citations [1]."
        else:
            text = f"Sarvam ({resolved}) processed: {user_text[:40]}"
        yield StreamToken(delta=text)
        yield StreamToken(delta="", prompt_tokens=36, completion_tokens=11, is_final=True)

    async def identify_language(self, text: str) -> dict[str, Any]:
        self.lid_calls.append(text)
        if any("\u0a80" <= ch <= "\u0aff" for ch in text):
            return {"language_code": "gu-IN", "script_code": "Gujr", "supported_tts": True, "request_id": "lid-gu"}
        if any("\u0900" <= ch <= "\u097f" for ch in text):
            return {"language_code": "hi-IN", "script_code": "Deva", "supported_tts": True, "request_id": "lid-hi"}
        return {"language_code": "en-IN", "script_code": "Latn", "supported_tts": True, "request_id": "lid-en"}

    async def transcribe_audio(
        self,
        *,
        audio_bytes: bytes,
        filename: str = "recording.webm",
        content_type: str = "audio/webm",
        language_code: str = "unknown",
        mode: str = "transcribe",
    ) -> dict[str, Any]:
        self.stt_calls.append({"size": len(audio_bytes), "language_code": language_code, "mode": mode})
        return {
            "transcript": "કેમ છો AURA AI",
            "language_code": "gu-IN" if language_code in ("unknown", "auto", "gu-IN") else language_code,
            "model": self._settings.sarvam_stt_model,
            "mode": mode,
            "request_id": "stt-test-1",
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
        resolved_speaker = speaker if (speaker and speaker != "auto") else (
            "pooja_gu_conversational" if language_code == "gu-IN" else "simran_en_conversation"
        )
        self.tts_calls.append(
            {
                "text": text,
                "language_code": language_code,
                "speaker": resolved_speaker,
                "pace": pace,
                "pitch": pitch,
                "loudness": loudness,
                "output_format": output_format,
            }
        )
        dummy_wav = b"RIFF$\x00\x00\x00WAVEfmt " + b"\x00" * 20
        return {
            "audio_base64": base64.b64encode(dummy_wav).decode("ascii"),
            "mime_type": "audio/mpeg" if output_format == "mp3" else "audio/wav",
            "language_code": language_code,
            "speaker": resolved_speaker,
            "model": self._settings.sarvam_tts_model,
            "request_id": "tts-test-1",
            "compatibility_note": None,
        }


def test_sarvam_secret_sanitization_and_provider_validation() -> None:
    leaked = (
        "Failed request api-subscription-key: sarvam_secret_98765 "
        "SARVAM_API_KEY=sk_live_abc123 sk-sarvam-abcdef123456 Bearer secret_bearer_999"
    )
    cleaned = sanitize_error_message(leaked)
    assert "sarvam_secret_98765" not in cleaned
    assert "sk_live_abc123" not in cleaned
    assert "sk-sarvam-abcdef123456" not in cleaned
    assert "secret_bearer_999" not in cleaned
    assert "[REDACTED]" in cleaned

    assert infer_provider_from_model("sarvam-105b") == "sarvam"
    assert infer_provider_from_model("sarvam-105b-conversations") == "sarvam"
    assert infer_provider_from_model("openai/gpt-oss-120b") == "groq"

    settings = Settings(GROQ_API_KEY="", SARVAM_API_KEY="")
    router = MultiProviderLLMService(
        settings=settings,
        groq=GroqClientService(settings),
        sarvam=SarvamClientService(settings),
    )

    for bad_provider in ("claude", "anthropic", "openai"):
        with pytest.raises(UnsupportedProviderError) as exc_info:
            router.resolve_provider_and_model(requested_provider=bad_provider)
        assert exc_info.value.status_code == 400
        assert exc_info.value.code == "UNSUPPORTED_PROVIDER"


def test_sarvam_unconfigured_no_silent_fallback(test_client) -> None:
    client, _app, fake_groq = test_client

    providers_res = client.get("/api/providers")
    assert providers_res.status_code == 200
    prov_body = providers_res.json()
    prov_ids = [p["id"] for p in prov_body["providers"]]
    assert set(prov_ids) == {"groq", "sarvam", "pollinations", "jina"}
    assert "claude" not in prov_ids
    sarvam_entry = next(p for p in prov_body["providers"] if p["id"] == "sarvam")
    assert sarvam_entry["configured"] is False

    health = client.get("/api/health").json()
    assert health["sarvam_configured"] is False
    assert "sarvam_api_key" not in health

    caps = client.get("/api/voice/capabilities").json()
    assert caps["sarvam_configured"] is False
    assert caps["stt_model"] == "saaras:v4"
    assert caps["tts_model"] == "bulbul:v4-flash"
    lang_codes = {item["code"] for item in caps["languages"]}
    assert {"en-IN", "hi-IN", "gu-IN", "te-IN", "ta-IN", "kn-IN", "mr-IN", "bn-IN", "pa-IN", "ml-IN", "od-IN"} <= lang_codes

    # Requesting Sarvam chat when unconfigured must emit SARVAM_NOT_CONFIGURED (zero fallback to Groq)
    calls_before = len(fake_groq.calls)
    sse_res = client.post(
        "/api/chat/stream",
        json={"message": "Hello Sarvam", "provider": "sarvam", "model": "sarvam-105b", "agent_id": "conversational"},
    )
    assert sse_res.status_code == 200
    events = _parse_sse_events(sse_res.text)
    error_events = [data for ev, data in events if ev == "error"]
    token_events = [data for ev, data in events if ev == "token"]
    assert len(error_events) == 1
    assert error_events[0]["code"] == "SARVAM_NOT_CONFIGURED"
    assert len(token_events) == 0
    assert len(fake_groq.calls) == calls_before

    # Requesting removed 'claude' provider surfaces UNSUPPORTED_PROVIDER
    claude_res = client.post(
        "/api/chat",
        json={"message": "Hello Claude", "provider": "claude", "agent_id": "conversational"},
    )
    assert claude_res.status_code == 400
    assert claude_res.json()["error"]["code"] == "UNSUPPORTED_PROVIDER"

    # Voice endpoints return 503 SARVAM_NOT_CONFIGURED cleanly
    speak_res = client.post("/api/voice/speak", json={"text": "Hello voice", "language_code": "en-IN"})
    assert speak_res.status_code == 503
    assert speak_res.json()["error"]["code"] == "SARVAM_NOT_CONFIGURED"

    stt_res = client.post(
        "/api/voice/transcribe",
        files={"file": ("clip.webm", b"dummy-audio-bytes", "audio/webm")},
    )
    assert stt_res.status_code == 503
    assert stt_res.json()["error"]["code"] == "SARVAM_NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_sarvam_mock_transport_chat_streaming_stt_tts_and_lid() -> None:
    captured_requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(
            {
                "url": str(request.url),
                "api_key": request.headers.get("api-subscription-key"),
                "content_type": request.headers.get("content-type", ""),
                "body": request.content.decode("utf-8", errors="replace") if "json" in request.headers.get("content-type", "") else "",
            }
        )
        if request.url.path == "/v1/chat/completions":
            payload = json.loads(request.content.decode("utf-8"))
            if payload.get("stream"):
                sse_body = (
                    'data: {"choices":[{"delta":{"reasoning_content":"Internal chain of thought "}}]}\n\n'
                    'data: {"choices":[{"delta":{"content":"Namaste "}}]}\n\n'
                    'data: {"choices":[{"delta":{"content":"from Sarvam 105B!"}}]}\n\n'
                    'data: {"choices":[],"usage":{"prompt_tokens":24,"completion_tokens":5}}\n\n'
                    "data: [DONE]\n\n"
                )
                return httpx.Response(200, text=sse_body, headers={"Content-Type": "text/event-stream"})
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": '```json\n{"ok": true, "provider": "sarvam"}\n```'}}]},
            )
        if request.url.path == "/text-lid":
            return httpx.Response(200, json={"language_code": "gu-IN", "script_code": "Gujr", "request_id": "req-lid"})
        if request.url.path == "/speech-to-text":
            return httpx.Response(200, json={"transcript": "Kem cho AURA", "language_code": "gu-IN", "request_id": "req-stt"})
        if request.url.path == "/text-to-speech":
            audio_b64 = base64.b64encode(b"RIFF\x00\x00\x00\x00WAVE").decode("ascii")
            return httpx.Response(200, json={"audios": [audio_b64], "request_id": "req-tts"})
        return httpx.Response(404, json={"detail": "Not found"})

    settings = Settings(SARVAM_API_KEY="sarvam-test-key-xyz")
    client = SarvamClientService(settings, transport=httpx.MockTransport(handler))

    # 1. Streaming sarvam-105b filters reasoning_content and emits real content
    chunks: list[StreamToken] = []
    async for tok in client.stream_chat(
        messages=[{"role": "user", "content": "Say hello in Hindi."}],
        model="sarvam-105b",
    ):
        chunks.append(tok)

    text_out = "".join(c.delta for c in chunks)
    assert text_out == "Namaste from Sarvam 105B!"
    assert "Internal chain of thought" not in text_out
    assert chunks[-1].is_final is True
    assert chunks[-1].prompt_tokens == 24
    assert chunks[-1].completion_tokens == 5

    chat_req_body = json.loads(captured_requests[0]["body"])
    assert captured_requests[0]["api_key"] == "sarvam-test-key-xyz"
    assert chat_req_body["model"] == "sarvam-105b"
    assert chat_req_body["reasoning_effort"] == "low"
    assert chat_req_body["max_tokens"] >= 700

    # 2. JSON helper on sarvam-105b-conversations strips fences
    json_raw = await client.complete_json(
        messages=[{"role": "system", "content": "JSON only"}, {"role": "user", "content": "check"}],
        model="sarvam-105b-conversations",
    )
    assert json.loads(json_raw) == {"ok": True, "provider": "sarvam"}

    # 3. Language Detection
    lid = await client.identify_language("કેમ છો")
    assert lid["language_code"] == "gu-IN"
    assert lid["script_code"] == "Gujr"
    assert lid["supported_tts"] is True

    # 4. STT (Saaras v4)
    stt = await client.transcribe_audio(audio_bytes=b"webm-audio-sample", mode="codemix", language_code="unknown")
    assert stt["transcript"] == "Kem cho AURA"
    assert stt["language_code"] == "gu-IN"
    assert stt["model"] == "saaras:v4"
    assert stt["mode"] == "codemix"

    # 5. TTS (Bulbul v4 Flash) auto-picks Gujarati persona when speaker=auto
    tts = await client.synthesize_speech(text="નમસ્તે ઓરા", language_code="gu-IN", speaker="auto")
    tts_req_body = json.loads(captured_requests[-1]["body"])
    assert tts_req_body["model"] == "bulbul:v4-flash"
    assert tts_req_body["target_language_code"] == "gu-IN"
    assert tts_req_body["speaker"] == "pooja_gu_conversational"
    assert tts["mime_type"] == "audio/wav"
    assert base64.b64decode(tts["audio_base64"]).startswith(b"RIFF")


@pytest.mark.asyncio
async def test_sarvam_105b_empty_content_fallback_to_conversations() -> None:
    models_seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        models_seen.append(body["model"])
        if body["model"] == "sarvam-105b":
            sse_empty = (
                'data: {"choices":[{"delta":{"reasoning_content":"Thinking until max tokens..."}}]}\n\n'
                'data: {"choices":[],"usage":{"prompt_tokens":40,"completion_tokens":2800}}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse_empty, headers={"Content-Type": "text/event-stream"})
        sse_ok = (
            'data: {"choices":[{"delta":{"content":"Direct Sarvam conversational reply."}}]}\n\n'
            'data: {"choices":[],"usage":{"prompt_tokens":40,"completion_tokens":6}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=sse_ok, headers={"Content-Type": "text/event-stream"})

    svc = SarvamClientService(Settings(SARVAM_API_KEY="sk-sarvam-test-123"), transport=httpx.MockTransport(handler))
    out: list[str] = []
    async for tok in svc.stream_chat(messages=[{"role": "user", "content": "Summarize document"}], model="sarvam-105b"):
        if tok.delta:
            out.append(tok.delta)

    assert "".join(out) == "Direct Sarvam conversational reply."
    assert models_seen == ["sarvam-105b", "sarvam-105b-conversations"]


def _make_sample_audio_bytes(fmt: str, codec: str, rate: int = 16000, layout: str = "mono") -> bytes:
    import io
    import av
    import numpy as np

    buf = io.BytesIO()
    container = av.open(buf, mode="w", format=fmt)
    stream = container.add_stream(codec, rate=rate, layout=layout)
    samples = (np.sin(2 * np.pi * 440.0 * np.arange(rate // 4) / rate) * 8000).astype(np.int16)
    frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="s16", layout="mono")
    frame.sample_rate = rate
    resampler = av.AudioResampler(format="s16", layout=layout, rate=rate)
    for rf in resampler.resample(frame):
        for pkt in stream.encode(rf):
            container.mux(pkt)
    for pkt in stream.encode(None):
        container.mux(pkt)
    container.close()
    return buf.getvalue()


@pytest.mark.asyncio
async def test_sarvam_audio_mime_normalization_and_conversion() -> None:
    from app.services.audio_utils import prepare_sarvam_stt_audio

    webm_bytes = _make_sample_audio_bytes("webm", "libopus", rate=48000)
    ogg_bytes = _make_sample_audio_bytes("ogg", "libopus", rate=48000)
    mka_bytes = _make_sample_audio_bytes("matroska", "pcm_s16le", rate=16000)

    # 1. Strip codecs=opus from browser MediaRecorder audio/webm;codecs=opus and keep original WebM bytes
    prep_webm = prepare_sarvam_stt_audio(
        audio_bytes=webm_bytes,
        filename="aura-mic.bin",
        content_type="audio/webm;codecs=opus",
    )
    assert prep_webm.content_type == "audio/webm"
    assert prep_webm.filename == "aura-mic.webm"
    assert prep_webm.audio_bytes == webm_bytes
    assert prep_webm.converted is False

    # 2. Strip codecs=opus from OGG Opus
    prep_ogg = prepare_sarvam_stt_audio(
        audio_bytes=ogg_bytes,
        filename="voice.ogg",
        content_type="audio/ogg; codecs=opus",
    )
    assert prep_ogg.content_type == "audio/ogg"
    assert prep_ogg.filename == "voice.ogg"
    assert prep_ogg.converted is False

    # 3. Genuinely unsupported container (Matroska / even if mislabeled as audio/webm;codecs=opus)
    # converts reliably to real 16kHz RIFF/WAVE instead of renaming unsupported container bytes.
    prep_mka = prepare_sarvam_stt_audio(
        audio_bytes=mka_bytes,
        filename="clip.mka",
        content_type="audio/webm;codecs=opus",
    )
    assert prep_mka.content_type == "audio/wav"
    assert prep_mka.filename == "clip.wav"
    assert prep_mka.converted is True
    assert prep_mka.audio_bytes[:4] == b"RIFF"
    assert prep_mka.audio_bytes[8:12] == b"WAVE"

    # 4. Multipart request sent to Sarvam carries normalized Content-Type: audio/webm
    seen_multipart_bodies: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/speech-to-text":
            seen_multipart_bodies.append(request.content)
            return httpx.Response(200, json={"transcript": "WebM opus ok", "language_code": "en-IN", "request_id": "r1"})
        return httpx.Response(404)

    svc = SarvamClientService(Settings(SARVAM_API_KEY="sk-sarvam-test-123"), transport=httpx.MockTransport(handler))
    res = await svc.transcribe_audio(
        audio_bytes=webm_bytes,
        filename="aura-mic.webm",
        content_type="audio/webm;codecs=opus",
    )
    assert res["transcript"] == "WebM opus ok"
    assert b"Content-Type: audio/webm\r\n" in seen_multipart_bodies[0]
    assert b"audio/webm;codecs=opus" not in seen_multipart_bodies[0]

    # 5. Reject HTML / non-audio payloads with 415 UNSUPPORTED_AUDIO_FORMAT
    with pytest.raises(SarvamUpstreamError) as bad_exc:
        prepare_sarvam_stt_audio(
            audio_bytes=b"<html><body>not audio</body></html>",
            filename="aura-mic.webm",
            content_type="audio/webm;codecs=opus",
        )
    assert bad_exc.value.status_code == 415
    assert bad_exc.value.code == "UNSUPPORTED_AUDIO_FORMAT"

    with pytest.raises(SarvamUpstreamError) as corrupt_exc:
        prepare_sarvam_stt_audio(
            audio_bytes=b"\x01\x02\x03corrupt_random_bytes\x99\xaa",
            filename="bad.unknown",
            content_type="audio/x-unknown",
        )
    assert corrupt_exc.value.status_code == 415
    assert corrupt_exc.value.code == "UNSUPPORTED_AUDIO_FORMAT"


@pytest.mark.asyncio
async def test_sarvam_error_mapping_auth_credits_and_rate_limit() -> None:
    secret = "sarvam_super_secret_token_999"

    async def fail_with(status_code: int, message: str):
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(status_code, json={"error": {"message": message}})

        svc = SarvamClientService(Settings(SARVAM_API_KEY=secret), transport=httpx.MockTransport(handler))
        await svc.complete_text(messages=[{"role": "user", "content": "hi"}], model="sarvam-105b-conversations")

    with pytest.raises(SarvamUpstreamError) as auth_exc:
        await fail_with(401, f"Unauthorized key {secret}")
    assert auth_exc.value.code == "SARVAM_AUTH_ERROR"
    assert auth_exc.value.status_code == 401
    assert secret not in auth_exc.value.message

    with pytest.raises(SarvamUpstreamError) as credit_exc:
        await fail_with(402, "Insufficient credits")
    assert credit_exc.value.code == "SARVAM_INSUFFICIENT_CREDITS"
    assert credit_exc.value.status_code == 402

    def rate_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}})

    svc_429 = SarvamClientService(Settings(SARVAM_API_KEY=secret), transport=httpx.MockTransport(rate_handler))
    with pytest.raises(SarvamRateLimitError) as rl_exc:
        await svc_429.synthesize_speech(text="Hello", language_code="en-IN")
    assert rl_exc.value.code == "SARVAM_RATE_LIMIT"
    assert rl_exc.value.status_code == 429


def test_sarvam_voice_router_and_all_five_agents_e2e(tmp_path: Path) -> None:
    def jina_handler(request: httpx.Request) -> httpx.Response:
        if "s.jina.ai" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "title": "Sarvam AI Official Docs",
                            "url": "https://docs.sarvam.ai/api-reference-docs/introduction",
                            "description": "Official Sarvam AI documentation for sarvam-105b, saaras:v4, and bulbul:v4-flash.",
                            "content": "Sarvam AI provides multilingual Indian language reasoning and speech APIs.",
                        }
                    ]
                },
            )
        return httpx.Response(404, json={"detail": "Not mocked"})

    settings = Settings(
        GROQ_API_KEY="",
        SARVAM_API_KEY="sarvam-live-stub-key",
        JINA_API_KEY="jina-live-stub-key",
        DATABASE_PATH=str(tmp_path / "sarvam_e2e.db"),
        UPLOAD_DIR=str(tmp_path / "uploads"),
    )
    settings.groq_api_key = ""
    settings.sarvam_api_key = "sarvam-live-stub-key"
    settings.jina_api_key = "jina-live-stub-key"

    app = create_app(settings=settings)
    with TestClient(app) as client:
        authenticate_test_client(client, app)
        stub_sarvam = _StubSarvamService(settings)
        stub_jina = JinaSearchService(settings, transport=httpx.MockTransport(jina_handler))
        app.state.sarvam = stub_sarvam
        app.state.orchestrator.sarvam = stub_sarvam
        app.state.research_orchestrator.sarvam = stub_sarvam
        app.state.search_service = stub_jina
        app.state.research_orchestrator.search_service = stub_jina
        app.state.provider_router.sync_clients(sarvam=stub_sarvam)

        # Provider status & Voice capabilities
        prov = {p["id"]: p for p in client.get("/api/providers").json()["providers"]}
        assert prov["sarvam"]["configured"] is True
        assert prov["groq"]["configured"] is False

        caps = client.get("/api/voice/capabilities").json()
        assert caps["sarvam_configured"] is True

        # Language ID + Bulbul TTS auto-language + Saaras STT
        lid_res = client.post("/api/voice/detect-language", json={"text": "ગુજરાતીમાં વાત કરો"})
        assert lid_res.status_code == 200
        assert lid_res.json()["language_code"] == "gu-IN"

        speak_res = client.post(
            "/api/voice/speak",
            json={"text": "હેલો ઓરા", "language_code": "auto", "auto_detect_language": True},
        )
        assert speak_res.status_code == 200
        assert speak_res.json()["language_code"] == "gu-IN"
        assert speak_res.json()["speaker"] == "pooja_gu_conversational"
        assert speak_res.json()["model"] == "bulbul:v4-flash"

        stt_res = client.post(
            "/api/voice/transcribe",
            data={"language_code": "unknown", "mode": "transcribe"},
            files={"file": ("voice.webm", b"fake-webm-bytes", "audio/webm")},
        )
        assert stt_res.status_code == 200
        assert stt_res.json()["transcript"] == "કેમ છો AURA AI"
        assert stt_res.json()["language_code"] == "gu-IN"

        empty_stt = client.post(
            "/api/voice/transcribe",
            files={"file": ("empty.webm", b"", "audio/webm")},
        )
        assert empty_stt.status_code == 400
        assert empty_stt.json()["error"]["code"] == "EMPTY_AUDIO"

        # Upload sample doc for Document Agent test
        upload = client.post(
            "/api/documents/upload",
            files={"file": ("sarvam_notes.txt", b"Sarvam 105B supports Saaras v4 and Bulbul v4 Flash.", "text/plain")},
        )
        assert upload.status_code == 201
        doc_id = upload.json()["id"]

        # Execute all 5 agents on Sarvam AI
        agent_cases = [
            ("conversational", {"message": "Namaste! Confirm Sarvam integration.", "agent_id": "conversational"}),
            ("coding", {"message": "Write a Python FastAPI dependency.", "agent_id": "coding"}),
            ("document", {"message": "Summarize the uploaded notes.", "agent_id": "document", "document_ids": [doc_id]}),
            ("productivity", {"message": "Plan my voice integration tasks.", "agent_id": "productivity"}),
            ("research", {"message": "Research Sarvam AI capabilities.", "agent_id": "research", "research_mode": "web_search"}),
        ]

        first_conv_id = ""
        for expected_agent, body in agent_cases:
            res = client.post(
                "/api/chat/stream",
                json={**body, "provider": "sarvam", "model": "sarvam-105b"},
            )
            assert res.status_code == 200
            events = _parse_sse_events(res.text)
            routing = next(d for ev, d in events if ev == "routing")
            done = next(d for ev, d in events if ev == "done")
            assert routing["agent_id"] == expected_agent
            assert routing["provider"] == "sarvam"
            assert done["message"]["model"] == "sarvam-105b"
            assert done["message"]["metadata"]["provider"] == "sarvam"
            if expected_agent == "conversational":
                first_conv_id = routing["conversation_id"]
            if expected_agent == "research":
                assert len(done["message"]["metadata"]["citations"]) >= 1

        # Sticky conversation provider persistence (follow-up without provider/model stays on sarvam-105b)
        follow = client.post(
            "/api/chat",
            json={"conversation_id": first_conv_id, "message": "Continue on this thread.", "agent_id": "conversational"},
        )
        assert follow.status_code == 200
        assert follow.json()["message"]["model"] == "sarvam-105b"
        assert follow.json()["message"]["metadata"]["provider"] == "sarvam"


@pytest.mark.asyncio
async def test_sarvam_stage81_voice_compatibility_pooling_and_ws_proxies(monkeypatch, tmp_path: Path) -> None:
    from app.services.sarvam_client import (
        CURATED_SARVAM_VOICES,
        VERIFIED_BULBUL_V3_SPEAKERS,
        VERIFIED_BULBUL_V4_SPEAKERS,
    )

    all_verified = VERIFIED_BULBUL_V4_SPEAKERS | VERIFIED_BULBUL_V3_SPEAKERS
    for entry in CURATED_SARVAM_VOICES:
        assert entry["id"] in all_verified, f"Unverified speaker ID in catalog: {entry['id']}"

    settings = Settings(SARVAM_API_KEY="sk-sarvam-stage81-test")
    captured_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/text-to-speech":
            captured_payloads.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={"audios": [base64.b64encode(b"ID3testmp3").decode("ascii")], "request_id": "tts-mp3"},
            )
        return httpx.Response(404)

    svc = SarvamClientService(settings, transport=httpx.MockTransport(handler))
    try:
        # 1. Persistent HTTP pooling reuses the same AsyncClient instance
        c1 = svc._get_http_client()
        c2 = svc._get_http_client()
        assert c1 is c2

        # 2. Invalid speaker raises 400 UNSUPPORTED_VOICE
        with pytest.raises(SarvamUpstreamError) as bad_voice:
            await svc.synthesize_speech(text="Hello", language_code="en-IN", speaker="__fake_voice_id__")
        assert bad_voice.value.status_code == 400
        assert bad_voice.value.code == "UNSUPPORTED_VOICE"

        # 3. Malayalam / Odia auto-match uses bulbul:v3 native speaker cleanly with compatibility note
        ml_res = await svc.synthesize_speech(
            text="നമസ്കാരം",
            language_code="ml-IN",
            speaker="auto",
            pace=1.1,
            pitch=-0.1,
            output_format="mp3",
        )
        assert ml_res["model"] == "bulbul:v3"
        assert ml_res["speaker"] == "shubh"
        assert ml_res["mime_type"] == "audio/mpeg"
        assert "bulbul v3" in (ml_res.get("compatibility_note") or "").lower()
        assert captured_payloads[-1]["pace"] == 1.1
        assert captured_payloads[-1]["pitch"] == -0.1
        assert captured_payloads[-1]["output_audio_codec"] == "mp3"

        # 4. Cross-language selection warns cleanly
        cross_res = await svc.synthesize_speech(
            text="வணக்கம்",
            language_code="ta-IN",
            speaker="pooja_gu_conversational",
        )
        assert "gu-IN" in (cross_res.get("compatibility_note") or "")
    finally:
        await svc.close()
        assert svc._http is None

    # 5. Unconfigured /ws/stt and /ws/tts emit SARVAM_NOT_CONFIGURED cleanly
    unconf_settings = Settings(
        GROQ_API_KEY="",
        SARVAM_API_KEY="",
        DATABASE_PATH=str(tmp_path / "unconf.db"),
        UPLOAD_DIR=str(tmp_path / "unconf_uploads"),
    )
    unconf_settings.groq_api_key = ""
    unconf_settings.sarvam_api_key = ""
    unconf_app = create_app(settings=unconf_settings)
    with TestClient(unconf_app) as client:
        authenticate_test_client(client, unconf_app)
        caps = client.get("/api/voice/capabilities").json()
        assert caps["realtime_stt_ws_path"] == "/api/voice/ws/stt"
        assert caps["streaming_tts_ws_path"] == "/api/voice/ws/tts"

        with client.websocket_connect("/api/voice/ws/stt") as ws_stt:
            err_evt = json.loads(ws_stt.receive_text())
            assert err_evt["type"] == "error"
            assert err_evt["code"] == "SARVAM_NOT_CONFIGURED"

        with client.websocket_connect("/api/voice/ws/tts") as ws_tts:
            err_evt = json.loads(ws_tts.receive_text())
            assert err_evt["type"] == "error"
            assert err_evt["code"] == "SARVAM_NOT_CONFIGURED"

    # 6. Mocked upstream WebSocket relay test for /ws/stt and /ws/tts + voice_mode in /api/chat/stream
    class _FakeUpstreamWS:
        def __init__(self, url: str) -> None:
            self.url = url
            self.sent: list[str] = []
            self.outgoing: asyncio.Queue[str | None] = asyncio.Queue()
            self.closed = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            self.closed = True
            await self.outgoing.put(None)

        async def send(self, payload: str) -> None:
            self.sent.append(payload)
            msg = json.loads(payload)
            if "/speech-to-text/ws" in self.url:
                if "audio" in msg:
                    await self.outgoing.put(json.dumps({"type": "events", "data": {"signal_type": "START_SPEECH"}}))
                elif msg.get("type") == "flush":
                    await self.outgoing.put(json.dumps({"type": "events", "data": {"signal_type": "END_SPEECH"}}))
                    await self.outgoing.put(
                        json.dumps({"type": "data", "data": {"transcript": "Hello AURA Voice", "language_code": "en-IN"}})
                    )
                    await self.outgoing.put(None)
            elif "/text-to-speech/ws" in self.url:
                if msg.get("type") == "text":
                    await self.outgoing.put(
                        json.dumps(
                            {
                                "type": "audio",
                                "data": {
                                    "content_type": "audio/mpeg",
                                    "audio": base64.b64encode(b"ID3chunk1").decode("ascii"),
                                },
                            }
                        )
                    )
                elif msg.get("type") == "flush":
                    await self.outgoing.put(json.dumps({"type": "event", "data": {"event_type": "final"}}))
                    await self.outgoing.put(None)

        def __aiter__(self):
            return self

        async def __anext__(self):
            item = await self.outgoing.get()
            if item is None:
                raise StopAsyncIteration
            return item

    import asyncio
    from app.routers import voice as voice_router_mod

    fake_upstream_sockets: list[_FakeUpstreamWS] = []

    def fake_ws_connect(url: str, **_kwargs):
        sock = _FakeUpstreamWS(url)
        fake_upstream_sockets.append(sock)
        return sock

    monkeypatch.setattr(voice_router_mod.websockets, "connect", fake_ws_connect)

    conf_settings = Settings(
        GROQ_API_KEY="",
        SARVAM_API_KEY="sk-sarvam-ws-ok",
        DATABASE_PATH=str(tmp_path / "conf_ws.db"),
        UPLOAD_DIR=str(tmp_path / "conf_ws_uploads"),
    )
    conf_settings.groq_api_key = ""
    conf_settings.sarvam_api_key = "sk-sarvam-ws-ok"
    conf_app = create_app(settings=conf_settings)
    with TestClient(conf_app) as client:
        authenticate_test_client(client, conf_app)
        stub_sarvam = _StubSarvamService(conf_settings)
        conf_app.state.sarvam = stub_sarvam
        conf_app.state.orchestrator.sarvam = stub_sarvam
        conf_app.state.provider_router.sync_clients(sarvam=stub_sarvam)

        with client.websocket_connect("/api/voice/ws/stt?language_code=unknown&mode=transcribe") as ws:
            ready = json.loads(ws.receive_text())
            assert ready["type"] == "ready"
            assert ready["model"] == "saaras:v4"
            ws.send_bytes(b"\x01\x00" * 160)
            ev_start = json.loads(ws.receive_text())
            assert ev_start["data"]["signal_type"] == "START_SPEECH"
            ws.send_text(json.dumps({"type": "flush"}))
            ev_end = json.loads(ws.receive_text())
            assert ev_end["data"]["signal_type"] == "END_SPEECH"
            ev_data = json.loads(ws.receive_text())
            assert ev_data["data"]["transcript"] == "Hello AURA Voice"

        with client.websocket_connect("/api/voice/ws/tts") as ws:
            ws.send_text(
                json.dumps(
                    {
                        "type": "config",
                        "data": {
                            "language_code": "auto",
                            "speaker": "auto",
                            "auto_detect_language": True,
                            "pace": 1.1,
                            "pitch": 0.05,
                        },
                    }
                )
            )
            ws.send_text(json.dumps({"type": "text", "data": {"text": "હેલો ઓરા"}}))
            resolved = json.loads(ws.receive_text())
            assert resolved["type"] == "config_resolved"
            assert resolved["data"]["language_code"] == "gu-IN"
            assert resolved["data"]["speaker"] == "pooja_gu_conversational"
            audio_evt = json.loads(ws.receive_text())
            assert audio_evt["type"] == "audio"
            assert audio_evt["data"]["chunk_index"] == 1
            ws.send_text(json.dumps({"type": "flush"}))
            final_evt = json.loads(ws.receive_text())
            assert final_evt["type"] == "final"

        # voice_mode chat stream prompt framing check
        chat_res = client.post(
            "/api/chat/stream",
            json={
                "message": "હેલો ઓરા",
                "agent_id": "conversational",
                "provider": "sarvam",
                "model": "sarvam-105b",
                "voice_mode": True,
                "voice_language": "gu-IN",
            },
        )
        assert chat_res.status_code == 200
        sent_sys = stub_sarvam.chat_calls[-1]["messages"][0]["content"]
        assert "Live Voice Assistant Mode Rules" in sent_sys
        assert "gu-IN" in sent_sys

        # voice_mode=True skips pre-stream LLM routing while keeping specialist auto-routing intact
        auto_voice = client.post(
            "/api/chat/stream",
            json={
                "message": "Debug this Python FastAPI error",
                "agent_id": "auto",
                "provider": "sarvam",
                "model": "sarvam-105b",
                "voice_mode": True,
                "voice_language": "en-IN",
            },
        )
        assert auto_voice.status_code == 200
        auto_events = _parse_sse_events(auto_voice.text)
        routing_ev = next(d for ev, d in auto_events if ev == "routing")
        assert routing_ev["agent_id"] == "coding"


def test_sarvam_ws_tts_wav_streaming_chunk_framing(tmp_path: Path, monkeypatch) -> None:
    """Verify Sarvam streaming WAV (44B RIFF header + raw PCM chunks) re-frames into playable WAV chunks."""
    import asyncio
    import base64
    import json
    import struct
    from fastapi.testclient import TestClient
    from app.core.config import Settings
    from app.main import create_app
    from app.routers import voice as voice_router_mod

    # Exact 44-byte streaming WAV header format emitted by Sarvam Bulbul WS (0xFFFFFFFF sizes)
    streaming_hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 0xFFFFFFFF, b"WAVE",
        b"fmt ", 16, 1, 1, 22050, 44100, 2, 16,
        b"data", 0xFFFFFFFF,
    )

    class _FakeWavStreamWS:
        def __init__(self, url: str, **_kwargs) -> None:
            self.url = url
            self.outgoing: asyncio.Queue[str | None] = asyncio.Queue()

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def send(self, payload: str) -> None:
            msg = json.loads(payload)
            if msg.get("type") == "text":
                await self.outgoing.put(
                    json.dumps({"type": "audio", "data": {"audio": base64.b64encode(streaming_hdr).decode("ascii")}})
                )
                pcm1 = b"\x01\x00\x02\x00\x03"  # odd byte intentionally splits across chunk boundary
                pcm2 = b"\x00\x04\x00\x05\x00"
                await self.outgoing.put(
                    json.dumps({"type": "audio", "data": {"audio": base64.b64encode(pcm1).decode("ascii")}})
                )
                await self.outgoing.put(
                    json.dumps({"type": "audio", "data": {"audio": base64.b64encode(pcm2).decode("ascii")}})
                )
            elif msg.get("type") == "flush":
                await self.outgoing.put(json.dumps({"type": "event", "data": {"event_type": "final"}}))
                await self.outgoing.put(None)

        def __aiter__(self):
            return self

        async def __anext__(self):
            item = await self.outgoing.get()
            if item is None:
                raise StopAsyncIteration
            return item

    monkeypatch.setattr(voice_router_mod.websockets, "connect", lambda url, **kw: _FakeWavStreamWS(url, **kw))

    conf = Settings(
        GROQ_API_KEY="",
        SARVAM_API_KEY="sk-sarvam-wav-ws",
        DATABASE_PATH=str(tmp_path / "wav_ws.db"),
        UPLOAD_DIR=str(tmp_path / "wav_ws_uploads"),
    )
    conf.groq_api_key = ""
    conf.sarvam_api_key = "sk-sarvam-wav-ws"
    app = create_app(settings=conf)

    with TestClient(app) as client:
        authenticate_test_client(client, app)
        with client.websocket_connect("/api/voice/ws/tts") as ws:
            ws.send_text(
                json.dumps(
                    {
                        "type": "config",
                        "data": {
                            "language_code": "en-IN",
                            "speaker": "simran_en_conversation",
                            "auto_detect_language": False,
                            "output_audio_codec": "wav",
                        },
                    }
                )
            )
            resolved = json.loads(ws.receive_text())
            assert resolved["type"] == "config_resolved"
            ws.send_text(json.dumps({"type": "text", "data": {"text": "Hello Aura!"}}))

            chunk1 = json.loads(ws.receive_text())
            assert chunk1["type"] == "audio"
            assert chunk1["data"]["chunk_index"] == 1
            assert chunk1["data"]["sample_rate"] == 22050
            wav1 = base64.b64decode(chunk1["data"]["audio"])
            assert wav1[:4] == b"RIFF"
            assert wav1[8:12] == b"WAVE"
            assert struct.unpack_from("<I", wav1, 4)[0] == len(wav1) - 8
            assert wav1[44:] == b"\x01\x00\x02\x00"

            chunk2 = json.loads(ws.receive_text())
            assert chunk2["data"]["chunk_index"] == 2
            wav2 = base64.b64decode(chunk2["data"]["audio"])
            assert wav2[:4] == b"RIFF"
            assert wav2[44:] == b"\x03\x00\x04\x00\x05\x00"

            ws.send_text(json.dumps({"type": "flush"}))
            final_evt = json.loads(ws.receive_text())
            assert final_evt["type"] == "final"
            assert final_evt["data"]["chunks"] == 2
