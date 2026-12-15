"""Voice AI REST + Realtime WebSocket routes powered by Sarvam Saaras v4 STT, Bulbul TTS, and LID."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import struct
import time
from typing import Any

import websockets
from fastapi import APIRouter, Depends, File, Form, UploadFile, WebSocket, WebSocketDisconnect

from app.core.config import Settings
from app.core.exceptions import AuraError, sanitize_error_message
from app.db.auth_repository import AuthRepository
from app.routers.deps import (
    get_app_settings,
    get_auth_repo,
    get_current_user,
    get_sarvam_service,
    get_ws_current_user,
)
from app.schemas.voice import (
    VoiceCapabilitiesResponse,
    VoiceDetectLanguageRequest,
    VoiceDetectLanguageResponse,
    VoiceSpeakRequest,
    VoiceSpeakResponse,
    VoiceTranscribeResponse,
    VoiceWsTicketRequest,
    VoiceWsTicketResponse,
)
from app.services.audio_utils import prepare_sarvam_stt_audio
from app.services.sarvam_client import (
    CURATED_SARVAM_VOICES,
    SARVAM_SUPPORTED_LANG_CODES,
    SARVAM_SUPPORTED_LANGUAGES,
    SarvamClientService,
    normalize_sarvam_language,
)
from app.services.security import sign_voice_ws_ticket

logger = logging.getLogger("aura.voice")
router = APIRouter(prefix="/api/voice", tags=["voice"])

MAX_AUDIO_UPLOAD_BYTES = 12 * 1024 * 1024


def _ws_error_payload(message: str, *, code: str = "VOICE_WS_ERROR") -> str:
    return json.dumps({"type": "error", "code": code, "message": sanitize_error_message(message)})


def _parse_wav_stream_chunk(raw_bytes: bytes) -> tuple[bytes, tuple[int, int, int] | None]:
    """Strip RIFF/WAVE header if present, returning (pcm_bytes, (channels, sample_rate, bits_per_sample) | None)."""
    if len(raw_bytes) >= 44 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE":
        pos = 12
        fmt_info: tuple[int, int, int] | None = None
        while pos + 8 <= len(raw_bytes):
            chunk_id = raw_bytes[pos : pos + 4]
            chunk_size = struct.unpack_from("<I", raw_bytes, pos + 4)[0]
            payload_start = pos + 8
            if chunk_id == b"fmt " and chunk_size >= 16 and payload_start + 16 <= len(raw_bytes):
                _audio_fmt, channels, sample_rate, _byte_rate, _block_align, bits = struct.unpack_from(
                    "<HHIIHH", raw_bytes, payload_start
                )
                fmt_info = (max(1, channels), max(8000, sample_rate), max(8, bits))
            if chunk_id == b"data":
                return raw_bytes[payload_start:], fmt_info
            # Handle malformed/unknown chunks safely without infinite loops
            step = chunk_size + (chunk_size % 2)
            pos = payload_start + step if step >= 0 else len(raw_bytes)
        return raw_bytes[44:], fmt_info
    return raw_bytes, None


def _wrap_pcm_as_wav(
    pcm_bytes: bytes,
    *,
    channels: int = 1,
    sample_rate: int = 22050,
    bits_per_sample: int = 16,
) -> bytes:
    """Wrap raw linear PCM bytes into a complete self-contained RIFF/WAVE container."""
    byte_rate = sample_rate * channels * (bits_per_sample // 8)
    block_align = channels * (bits_per_sample // 8)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + len(pcm_bytes),
        b"WAVE",
        b"fmt ",
        16,
        1,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
        b"data",
        len(pcm_bytes),
    )
    return header + pcm_bytes


@router.get("/capabilities", response_model=VoiceCapabilitiesResponse)
async def voice_capabilities(
    settings: Settings = Depends(get_app_settings),
    sarvam: SarvamClientService = Depends(get_sarvam_service),
) -> VoiceCapabilitiesResponse:
    return VoiceCapabilitiesResponse(
        sarvam_configured=sarvam.is_configured,
        stt_model=settings.sarvam_stt_model,
        tts_model=settings.sarvam_tts_model,
        v3_tts_model=settings.sarvam_v3_tts_model,
        lid_supported=True,
        realtime_stt_ws_path="/api/voice/ws/stt",
        streaming_tts_ws_path="/api/voice/ws/tts",
        languages=SARVAM_SUPPORTED_LANGUAGES,
        speakers=CURATED_SARVAM_VOICES,
    )


@router.post("/transcribe", response_model=VoiceTranscribeResponse)
async def transcribe_voice_audio(
    file: UploadFile = File(...),
    language_code: str = Form(default="unknown"),
    mode: str = Form(default="transcribe"),
    current_user: dict[str, Any] = Depends(get_current_user),
    sarvam: SarvamClientService = Depends(get_sarvam_service),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> VoiceTranscribeResponse:
    started = time.perf_counter()
    raw_bytes = await file.read(MAX_AUDIO_UPLOAD_BYTES + 1)
    if len(raw_bytes) > MAX_AUDIO_UPLOAD_BYTES:
        raise AuraError(
            "Audio recording exceeds the 12 MB upload limit.",
            code="AUDIO_TOO_LARGE",
            status_code=413,
        )
    if not raw_bytes:
        raise AuraError("No audio bytes were received.", code="EMPTY_AUDIO", status_code=400)

    prepared = prepare_sarvam_stt_audio(
        audio_bytes=raw_bytes,
        filename=file.filename or "recording.webm",
        content_type=file.content_type or "audio/webm",
    )

    result = await sarvam.transcribe_audio(
        audio_bytes=prepared.audio_bytes,
        filename=prepared.filename,
        content_type=prepared.content_type,
        language_code=language_code,
        mode=mode,
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    result["latency_ms"] = latency_ms
    try:
        await auth_repo.log_ai_usage(
            user_id=current_user["id"],
            agent_id="conversational",
            provider="sarvam",
            model="saaras:v4",
            feature="voice_stt",
            success=True,
            latency_ms=latency_ms,
        )
    except Exception:
        pass
    return VoiceTranscribeResponse(**result)


@router.post("/speak", response_model=VoiceSpeakResponse)
async def synthesize_voice_speech(
    payload: VoiceSpeakRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    sarvam: SarvamClientService = Depends(get_sarvam_service),
    auth_repo: AuthRepository = Depends(get_auth_repo),
) -> VoiceSpeakResponse:
    started = time.perf_counter()
    target_lang = normalize_sarvam_language(payload.language_code, fallback="en-IN")
    speaker_to_use = payload.speaker

    if payload.auto_detect_language or (payload.language_code or "").strip().lower() == "auto":
        try:
            lid = await sarvam.identify_language(payload.text)
            detected = str(lid.get("language_code") or "").strip()
            if detected in SARVAM_SUPPORTED_LANG_CODES:
                target_lang = detected
        except Exception:
            pass

    result = await sarvam.synthesize_speech(
        text=payload.text,
        language_code=target_lang,
        speaker=speaker_to_use,
        pace=payload.pace,
        pitch=payload.pitch,
        loudness=payload.loudness,
        output_format=payload.output_format,
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    try:
        await auth_repo.log_ai_usage(
            user_id=current_user["id"],
            agent_id="conversational",
            provider="sarvam",
            model=str(result.get("model") or "bulbul:v4-flash"),
            feature="voice_tts",
            success=True,
            latency_ms=latency_ms,
        )
    except Exception:
        pass
    return VoiceSpeakResponse(**result)


@router.post("/detect-language", response_model=VoiceDetectLanguageResponse)
async def detect_text_language(
    payload: VoiceDetectLanguageRequest,
    _current_user: dict[str, Any] = Depends(get_current_user),
    sarvam: SarvamClientService = Depends(get_sarvam_service),
) -> VoiceDetectLanguageResponse:
    result = await sarvam.identify_language(payload.text)
    return VoiceDetectLanguageResponse(**result)


@router.post("/ws-ticket", response_model=VoiceWsTicketResponse)
async def create_voice_ws_ticket(
    payload: VoiceWsTicketRequest | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    settings: Settings = Depends(get_app_settings),
    sarvam: SarvamClientService = Depends(get_sarvam_service),
) -> VoiceWsTicketResponse:
    """Mint a 30-second, single-use signed ticket for Voice STT/TTS WebSockets."""
    if not sarvam.is_configured:
        raise AuraError(
            "Sarvam voice streaming is unavailable because SARVAM_API_KEY is not configured on the backend. "
            "Configure SARVAM_API_KEY in Render or switch Voice Engine to Browser Web Speech.",
            code="SARVAM_NOT_CONFIGURED",
            status_code=503,
        )
    if not settings.auth_secret_key:
        raise AuraError(
            "Voice WebSocket authentication secret is not configured on the backend.",
            code="AUTH_SECRET_MISSING",
            status_code=503,
        )
    purpose = payload.purpose if payload is not None else "stt"
    ticket, expires_in = sign_voice_ws_ticket(
        settings.auth_secret_key,
        user_id=str(current_user["id"]),
        purpose=purpose,
        ttl_seconds=30,
    )
    return VoiceWsTicketResponse(
        ticket=ticket,
        purpose=purpose,
        expires_in=expires_in,
        sarvam_configured=True,
    )


@router.websocket("/ws/stt")
async def realtime_stt_websocket(websocket: WebSocket) -> None:
    """Bi-directional Realtime STT WebSocket proxy to Sarvam Saaras v4 with VAD signals."""
    ws_user = await get_ws_current_user(websocket, expected_purpose="stt")
    if ws_user is None:
        await websocket.close(code=1008, reason="Authentication required")
        return
    await websocket.accept()
    sarvam: SarvamClientService = websocket.app.state.sarvam
    settings: Settings = websocket.app.state.settings

    if not sarvam.is_configured:
        await websocket.send_text(
            _ws_error_payload(
                "Sarvam Realtime STT is unavailable because SARVAM_API_KEY is missing on the backend.",
                code="SARVAM_NOT_CONFIGURED",
            )
        )
        await websocket.close(code=1008)
        return

    qp = websocket.query_params
    language_code = qp.get("language_code", "unknown")
    mode = qp.get("mode", "transcribe")
    high_vad = qp.get("high_vad_sensitivity", "true").lower() != "false"
    vad_signals = qp.get("vad_signals", "true").lower() != "false"
    try:
        sample_rate = max(8000, min(48000, int(qp.get("sample_rate", "16000"))))
    except ValueError:
        sample_rate = 16000

    upstream_url = sarvam.build_stt_ws_url(
        language_code=language_code,
        mode=mode,
        high_vad_sensitivity=high_vad,
        vad_signals=vad_signals,
        sample_rate=sample_rate,
    )

    try:
        async with websockets.connect(
            upstream_url,
            additional_headers=sarvam.ws_auth_headers(),
            open_timeout=10.0,
            close_timeout=5.0,
            max_size=4 * 1024 * 1024,
        ) as sarvam_ws:
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "ready",
                        "model": settings.sarvam_stt_model,
                        "language_code": language_code,
                        "mode": mode,
                        "sample_rate": sample_rate,
                    }
                )
            )

            async def client_to_sarvam() -> None:
                while True:
                    message = await websocket.receive()
                    if message.get("type") == "websocket.disconnect":
                        break
                    raw_bytes = message.get("bytes")
                    if raw_bytes:
                        frame = {
                            "audio": {
                                "data": base64.b64encode(raw_bytes).decode("ascii"),
                                "sample_rate": sample_rate,
                                "encoding": "audio/wav",
                            }
                        }
                        await sarvam_ws.send(json.dumps(frame))
                        continue
                    text_data = message.get("text")
                    if not text_data:
                        continue
                    try:
                        parsed = json.loads(text_data)
                    except json.JSONDecodeError:
                        continue
                    msg_type = parsed.get("type")
                    if msg_type == "ping":
                        await websocket.send_text(json.dumps({"type": "pong"}))
                    elif msg_type == "flush":
                        await sarvam_ws.send(json.dumps({"type": "flush"}))
                    elif isinstance(parsed.get("audio"), dict):
                        await sarvam_ws.send(text_data)

            async def sarvam_to_client() -> None:
                async for raw_msg in sarvam_ws:
                    if isinstance(raw_msg, bytes):
                        continue
                    try:
                        payload = json.loads(raw_msg)
                        if payload.get("type") == "error":
                            err_msg = str((payload.get("data") or {}).get("message") or "Sarvam STT stream error")
                            await websocket.send_text(_ws_error_payload(err_msg, code="SARVAM_STT_WS_ERROR"))
                            continue
                    except Exception:
                        pass
                    await websocket.send_text(raw_msg)

            up_task = asyncio.create_task(client_to_sarvam())
            down_task = asyncio.create_task(sarvam_to_client())
            done, pending = await asyncio.wait(
                {up_task, down_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
            for d in done:
                exc = d.exception()
                if exc and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                    raise exc
    except WebSocketDisconnect:
        return
    except Exception as exc:
        safe_msg = sanitize_error_message(str(exc)) or "Realtime STT connection closed unexpectedly."
        logger.warning("Realtime STT WS error: %s", safe_msg)
        try:
            await websocket.send_text(_ws_error_payload(safe_msg, code="SARVAM_STT_WS_ERROR"))
            await websocket.close(code=1011)
        except Exception:
            pass


@router.websocket("/ws/tts")
async def streaming_tts_websocket(websocket: WebSocket) -> None:
    """Streaming TTS WebSocket proxy to Sarvam Bulbul v4 Flash (low-latency incremental audio chunks)."""
    ws_user = await get_ws_current_user(websocket, expected_purpose="tts")
    if ws_user is None:
        await websocket.close(code=1008, reason="Authentication required")
        return
    await websocket.accept()
    sarvam: SarvamClientService = websocket.app.state.sarvam

    if not sarvam.is_configured:
        await websocket.send_text(
            _ws_error_payload(
                "Sarvam Streaming TTS is unavailable because SARVAM_API_KEY is missing on the backend.",
                code="SARVAM_NOT_CONFIGURED",
            )
        )
        await websocket.close(code=1008)
        return

    started = time.perf_counter()
    try:
        # 1. Wait for initial config frame from client
        init_raw = await asyncio.wait_for(websocket.receive_text(), timeout=10.0)
        init_msg = json.loads(init_raw)
        if init_msg.get("type") != "config" or not isinstance(init_msg.get("data"), dict):
            await websocket.send_text(_ws_error_payload("Expected initial TTS 'config' frame.", code="INVALID_TTS_CONFIG"))
            await websocket.close(code=1008)
            return

        cfg = init_msg["data"]
        req_lang = str(cfg.get("language_code") or "en-IN").strip()
        req_speaker = cfg.get("speaker")
        auto_detect = bool(cfg.get("auto_detect_language", False))
        pace = round(max(0.5, min(2.0, float(cfg.get("pace", 1.0)))), 2)
        pitch = round(max(-0.5, min(0.5, float(cfg.get("pitch", 0.0)))), 2)
        loudness = round(max(0.2, min(2.5, float(cfg.get("loudness", 1.0)))), 2)
        raw_codec = str(cfg.get("output_audio_codec") or "wav").lower()
        codec = "mp3" if raw_codec == "mp3" else "wav"

        pending_frames: list[dict[str, Any]] = []
        # Pre-connect immediately whenever language is already resolved by STT or selection;
        # only pause for /text-lid when req_lang is explicitly 'auto' / 'unknown'.
        needs_lid = req_lang.lower() in ("auto", "unknown") or (auto_detect and req_lang not in SARVAM_SUPPORTED_LANG_CODES)

        def _detect_indian_script_fast(sample: str) -> str | None:
            for ch in sample:
                o = ord(ch)
                if 0x0A80 <= o <= 0x0AFF:
                    return "gu-IN"
                if 0x0C00 <= o <= 0x0C7F:
                    return "te-IN"
                if 0x0B80 <= o <= 0x0BFF:
                    return "ta-IN"
                if 0x0C80 <= o <= 0x0CFF:
                    return "kn-IN"
                if 0x0D00 <= o <= 0x0D7F:
                    return "ml-IN"
                if 0x0B00 <= o <= 0x0B7F:
                    return "od-IN"
                if 0x0A00 <= o <= 0x0A7F:
                    return "pa-IN"
                if 0x0980 <= o <= 0x09FF:
                    return "bn-IN"
            return None

        # 2. If auto-LID requested and language isn't already known, gather first text chunk quickly
        resolved_lang = req_lang
        if needs_lid:
            first_text = ""
            while not first_text:
                raw_txt = await websocket.receive_text()
                msg = json.loads(raw_txt)
                mtype = msg.get("type")
                if mtype == "cancel":
                    await websocket.send_text(json.dumps({"type": "cancelled"}))
                    await websocket.close(code=1000)
                    return
                if mtype == "text":
                    pending_frames.append(msg)
                    first_text = str((msg.get("data") or {}).get("text") or "").strip()
                elif mtype == "flush":
                    pending_frames.append(msg)
                    break
            if first_text:
                fast_script_lang = _detect_indian_script_fast(first_text)
                if fast_script_lang:
                    resolved_lang = fast_script_lang
                else:
                    try:
                        lid = await sarvam.identify_language(first_text)
                        detected = str(lid.get("language_code") or "").strip()
                        resolved_lang = detected if detected in SARVAM_SUPPORTED_LANG_CODES else "en-IN"
                    except Exception:
                        resolved_lang = "en-IN"
            else:
                resolved_lang = "en-IN"

        resolved_model, resolved_speaker, target_lang, compat_note = sarvam.resolve_tts_voice_and_model(
            language_code=resolved_lang,
            speaker=req_speaker,
        )
        await websocket.send_text(
            json.dumps(
                {
                    "type": "config_resolved",
                    "data": {
                        "model": resolved_model,
                        "speaker": resolved_speaker,
                        "language_code": target_lang,
                        "compatibility_note": compat_note,
                    },
                }
            )
        )

        upstream_url = sarvam.build_tts_ws_url(model=resolved_model, send_completion_event=True)
        config_data: dict[str, Any] = {
            "speaker": resolved_speaker,
            "target_language_code": target_lang,
            "output_audio_codec": codec,
            "pace": pace,
            "loudness": loudness,
            "enable_preprocessing": True,
        }
        if pitch != 0.0:
            config_data["pitch"] = pitch

        # Shared state across potential idle reconnect before first text frame arrives
        client_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        client_closed = False
        cancelled = False

        async def _drain_client() -> None:
            nonlocal client_closed, cancelled
            try:
                while True:
                    raw = await websocket.receive_text()
                    frame = json.loads(raw)
                    await client_queue.put(frame)
                    if frame.get("type") == "cancel":
                        cancelled = True
                        break
            except WebSocketDisconnect:
                client_closed = True
                await client_queue.put(None)
            except Exception:
                client_closed = True
                await client_queue.put(None)

        drain_task = asyncio.create_task(_drain_client())
        try:
            for queued in pending_frames:
                await client_queue.put(queued)

            has_text = False
            finished = False
            buffered_frames: list[dict[str, Any]] = []

            while not cancelled and not client_closed and not finished:
                async with websockets.connect(
                    upstream_url,
                    additional_headers=sarvam.ws_auth_headers(),
                    open_timeout=10.0,
                    close_timeout=5.0,
                    max_size=8 * 1024 * 1024,
                ) as sarvam_ws:
                    tts_started = time.perf_counter()
                    await sarvam_ws.send(json.dumps({"type": "config", "data": config_data}))

                    # Resend buffered text frames if we reconnected before first audio
                    for prev_frame in buffered_frames:
                        if prev_frame.get("type") == "text":
                            has_text = True
                        await sarvam_ws.send(json.dumps(prev_frame))

                    first_audio_sent = False
                    chunk_index = 0
                    wav_header_parsed = False
                    wav_channels = 1
                    wav_sample_rate = 22050
                    wav_bits_per_sample = 16
                    pcm_carry = b""

                    async def client_to_sarvam() -> None:
                        nonlocal cancelled, has_text, tts_started, finished
                        while True:
                            frame = await client_queue.get()
                            if frame is None:
                                return
                            ftype = frame.get("type")
                            if ftype == "cancel":
                                cancelled = True
                                finished = True
                                await websocket.send_text(json.dumps({"type": "cancelled"}))
                                return
                            if ftype == "text":
                                txt = str((frame.get("data") or {}).get("text") or "").strip()
                                if not txt:
                                    continue
                                if not has_text:
                                    tts_started = time.perf_counter()
                                    has_text = True
                                buffered_frames.append(frame)
                                await sarvam_ws.send(json.dumps(frame))
                            elif ftype == "flush":
                                if has_text:
                                    buffered_frames.append(frame)
                                    await sarvam_ws.send(json.dumps(frame))
                                else:
                                    finished = True
                                    await websocket.send_text(
                                        json.dumps({"type": "final", "data": {"chunks": 0, "total_ms": 0}})
                                    )
                                    return

                    async def sarvam_to_client() -> None:
                        nonlocal first_audio_sent, chunk_index, finished
                        nonlocal wav_header_parsed, wav_channels, wav_sample_rate, wav_bits_per_sample, pcm_carry
                        async for raw_msg in sarvam_ws:
                            if cancelled:
                                return
                            if isinstance(raw_msg, bytes):
                                continue
                            parsed = json.loads(raw_msg)
                            ptype = parsed.get("type")
                            if ptype == "audio":
                                data_obj = parsed.get("data") or {}
                                b64_audio = str(data_obj.get("audio") or "")
                                if not b64_audio:
                                    continue
                                out_data = dict(data_obj)

                                if codec == "wav":
                                    try:
                                        decoded_bytes = base64.b64decode(b64_audio)
                                    except Exception:
                                        decoded_bytes = b""

                                    if decoded_bytes.startswith(b"RIFF") and decoded_bytes[8:12] == b"WAVE":
                                        pcm_bytes, fmt_info = _parse_wav_stream_chunk(decoded_bytes)
                                        if fmt_info:
                                            wav_channels, wav_sample_rate, wav_bits_per_sample = fmt_info
                                        wav_header_parsed = True
                                    elif wav_header_parsed:
                                        pcm_bytes = decoded_bytes
                                    else:
                                        pcm_bytes = b""

                                    if wav_header_parsed:
                                        if pcm_carry:
                                            pcm_bytes = pcm_carry + pcm_bytes
                                            pcm_carry = b""
                                        if wav_bits_per_sample == 16 and (len(pcm_bytes) % 2) == 1:
                                            pcm_carry = pcm_bytes[-1:]
                                            pcm_bytes = pcm_bytes[:-1]
                                        if not pcm_bytes:
                                            continue
                                        framed_wav = _wrap_pcm_as_wav(
                                            pcm_bytes,
                                            channels=wav_channels,
                                            sample_rate=wav_sample_rate,
                                            bits_per_sample=wav_bits_per_sample,
                                        )
                                        out_data["audio"] = base64.b64encode(framed_wav).decode("ascii")
                                        out_data["content_type"] = "audio/wav"
                                        out_data["sample_rate"] = wav_sample_rate
                                        out_data["channels"] = wav_channels
                                        out_data["bits_per_sample"] = wav_bits_per_sample

                                chunk_index += 1
                                out_data["chunk_index"] = chunk_index
                                if not first_audio_sent:
                                    first_audio_sent = True
                                    out_data["ttfb_ms"] = int((time.perf_counter() - tts_started) * 1000)
                                await websocket.send_text(json.dumps({"type": "audio", "data": out_data}))
                            elif ptype == "event" and (parsed.get("data") or {}).get("event_type") == "final":
                                finished = True
                                await websocket.send_text(
                                    json.dumps(
                                        {
                                            "type": "final",
                                            "data": {
                                                "chunks": chunk_index,
                                                "total_ms": int((time.perf_counter() - tts_started) * 1000),
                                            },
                                        }
                                    )
                                )
                                return
                            elif ptype == "error":
                                finished = True
                                err_msg = str((parsed.get("data") or {}).get("message") or "Sarvam streaming TTS error")
                                await websocket.send_text(_ws_error_payload(err_msg, code="SARVAM_TTS_WS_ERROR"))
                                return

                    up_task = asyncio.create_task(client_to_sarvam())
                    down_task = asyncio.create_task(sarvam_to_client())
                    done, pending = await asyncio.wait(
                        {up_task, down_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for p in pending:
                        p.cancel()
                    for d in done:
                        exc = d.exception()
                        if exc and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                            raise exc

                    # If upstream closed quietly from idle BEFORE any text arrived, loop to reconnect seamlessly.
                    if not finished and not has_text and not cancelled and not client_closed:
                        logger.debug("Sarvam TTS WS idle closed before text arrived; keeping proxy alive.")
                        continue
                    if not finished and not cancelled and not client_closed and first_audio_sent:
                        finished = True
                        await websocket.send_text(
                            json.dumps(
                                {
                                    "type": "final",
                                    "data": {
                                        "chunks": chunk_index,
                                        "total_ms": int((time.perf_counter() - tts_started) * 1000),
                                    },
                                }
                            )
                        )
                    break
        finally:
            drain_task.cancel()
    except WebSocketDisconnect:
        return
    except AuraError as exc:
        try:
            await websocket.send_text(_ws_error_payload(exc.message, code=exc.code))
            await websocket.close(code=1008)
        except Exception:
            pass
    except Exception as exc:
        safe_msg = sanitize_error_message(str(exc)) or "Streaming TTS connection failed."
        logger.warning("Streaming TTS WS error: %s", safe_msg)
        try:
            await websocket.send_text(_ws_error_payload(safe_msg, code="SARVAM_TTS_WS_ERROR"))
            await websocket.close(code=1011)
        except Exception:
            pass
