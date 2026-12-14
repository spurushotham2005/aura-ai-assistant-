"""Audio container detection, MIME normalization, and safe conversion to Sarvam-compatible formats."""

from __future__ import annotations

import io
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.exceptions import SarvamUpstreamError

logger = logging.getLogger("aura.audio")

# Exact MIME types accepted by Sarvam AI's /speech-to-text endpoint (saaras:v4).
SARVAM_STT_ALLOWED_MIME_TYPES: frozenset[str] = frozenset(
    {
        "audio/mpeg",
        "audio/mp3",
        "audio/mpeg3",
        "audio/x-mpeg-3",
        "audio/x-mp3",
        "audio/wav",
        "audio/x-wav",
        "audio/wave",
        "audio/pcm_s16le",
        "audio/l16",
        "audio/raw",
        "application/octet-stream",
        "audio/aac",
        "audio/x-aac",
        "audio/aiff",
        "audio/x-aiff",
        "audio/ogg",
        "audio/opus",
        "audio/flac",
        "audio/x-flac",
        "audio/mp4",
        "audio/x-m4a",
        "audio/amr",
        "audio/x-ms-wma",
        "audio/webm",
        "video/webm",
    }
)

_MIME_TO_EXT: dict[str, str] = {
    "audio/webm": ".webm",
    "video/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mpeg3": ".mp3",
    "audio/x-mpeg-3": ".mp3",
    "audio/x-mp3": ".mp3",
    "audio/mp4": ".mp4",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/x-aac": ".aac",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
    "audio/aiff": ".aiff",
    "audio/x-aiff": ".aiff",
    "audio/amr": ".amr",
    "audio/x-ms-wma": ".wma",
    "audio/pcm_s16le": ".pcm",
    "audio/l16": ".pcm",
    "audio/raw": ".raw",
}

_EXT_TO_MIME: dict[str, str] = {
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/opus",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".mp4": "audio/mp4",
    ".m4a": "audio/x-m4a",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
    ".amr": "audio/amr",
    ".wma": "audio/x-ms-wma",
}

_MIME_ALIASES: dict[str, str] = {
    "video/webm": "audio/webm",
    "audio/x-webm": "audio/webm",
    "audio/x-ogg": "audio/ogg",
    "application/ogg": "audio/ogg",
    "audio/m4a": "audio/x-m4a",
    "audio/mp4a-latm": "audio/mp4",
    "video/mp4": "audio/mp4",
    "audio/wave": "audio/wav",
    "audio/x-wav": "audio/wav",
    "audio/vnd.wave": "audio/wav",
    "audio/x-mp3": "audio/mp3",
    "audio/x-mpeg": "audio/mpeg",
    "audio/x-flac": "audio/flac",
}

_RAW_PCM_MIME_TYPES: frozenset[str] = frozenset({"audio/pcm_s16le", "audio/l16", "audio/raw"})


@dataclass(frozen=True, slots=True)
class PreparedAudio:
    """Normalized and Sarvam-ready audio payload."""

    audio_bytes: bytes
    filename: str
    content_type: str
    converted: bool = False


def strip_mime_parameters(content_type: str | None) -> str:
    """Extract lowercase base MIME type without optional parameters (e.g. ';codecs=opus')."""
    base = (content_type or "").split(";", 1)[0].strip().lower()
    if not base:
        return ""
    return _MIME_ALIASES.get(base, base)


def ensure_filename_extension(filename: str | None, content_type: str) -> str:
    """Return a clean filename whose extension accurately matches the payload container."""
    raw_name = os.path.basename((filename or "").strip()) or "recording"
    stem = Path(raw_name).stem or "recording"
    target_ext = _MIME_TO_EXT.get(content_type, ".wav")
    return f"{stem}{target_ext}"


def _is_obviously_non_audio(head: bytes) -> bool:
    if not head:
        return True
    trimmed = head.lstrip()
    lower_trimmed = trimmed[:32].lower()
    if (
        lower_trimmed.startswith(b"<!doctype")
        or lower_trimmed.startswith(b"<html")
        or lower_trimmed.startswith(b"<svg")
        or lower_trimmed.startswith(b"<?xml")
        or lower_trimmed.startswith(b"%pdf-")
        or head.startswith(b"\x89PNG\r\n\x1a\n")
        or head.startswith(b"\xff\xd8\xff")
        or head.startswith(b"GIF87a")
        or head.startswith(b"GIF89a")
        or head.startswith(b"PK\x03\x04")
        or head.startswith(b"MZ")
    ):
        return True
    if lower_trimmed.startswith((b"{", b"[")) and b'"' in head[:96]:
        return True
    return False


def sniff_audio_container(audio_bytes: bytes) -> tuple[str | None, bool]:
    """Identify binary container MIME from magic bytes and report (mime_type, is_obviously_invalid)."""
    head = audio_bytes[:128]
    if _is_obviously_non_audio(head):
        return None, True

    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav", False
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        low = audio_bytes[:256].lower()
        if b"webm" in low:
            return "audio/webm", False
        if b"matroska" in low:
            return "audio/x-matroska", False
        # Default EBML audio capture without explicit doctype string inside first 256 bytes: check further
        if b"webm" in audio_bytes[:4096].lower():
            return "audio/webm", False
        return "audio/x-matroska", False
    if head.startswith(b"OggS"):
        return "audio/ogg", False
    if head.startswith(b"fLaC"):
        return "audio/flac", False
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xF6) == 0xF0:
        return "audio/aac", False
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "audio/mpeg", False
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand == b"M4A ":
            return "audio/x-m4a", False
        if brand == b"3gp4" or brand.startswith(b"3g"):
            return "audio/3gpp", False
        return "audio/mp4", False
    if len(head) >= 12 and head[:4] == b"FORM" and head[8:12] in (b"AIFF", b"AIFC"):
        return "audio/aiff", False
    if head.startswith(b"#!AMR"):
        return "audio/amr", False
    if head.startswith(b"\x30\x26\xb2\x75\x8e\x66\xcf\x11"):
        return "audio/x-ms-wma", False
    if head.startswith(b"caff"):
        return "audio/x-caf", False
    if head.startswith(b".snd"):
        return "audio/basic", False
    return None, False


def convert_audio_to_wav(audio_bytes: bytes, *, source_hint: str | None = None) -> bytes:
    """Convert unsupported or non-standard audio bytes into 16kHz mono 16-bit PCM WAV."""
    pyav_err: str | None = None
    try:
        import av  # type: ignore[import-not-found]

        in_buf = io.BytesIO(audio_bytes)
        out_buf = io.BytesIO()
        open_kwargs: dict[str, Any] = {}
        if source_hint:
            open_kwargs["format"] = source_hint

        try:
            in_container = av.open(in_buf, **open_kwargs)
        except Exception:
            if open_kwargs:
                in_buf.seek(0)
                in_container = av.open(in_buf)
            else:
                raise

        try:
            audio_streams = [s for s in in_container.streams if s.type == "audio"]
            if not audio_streams:
                raise ValueError("No audio stream found inside media container.")

            out_container = av.open(out_buf, mode="w", format="wav")
            out_stream = out_container.add_stream("pcm_s16le", rate=16000, layout="mono")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)

            decoded_frames = 0
            for frame in in_container.decode(audio=0):
                decoded_frames += 1
                for resampled in resampler.resample(frame):
                    for packet in out_stream.encode(resampled):
                        out_container.mux(packet)

            for packet in out_stream.encode(None):
                out_container.mux(packet)
            out_container.close()

            if decoded_frames == 0:
                raise ValueError("Media container contained zero decodable audio frames.")
            wav_bytes = out_buf.getvalue()
            if len(wav_bytes) <= 44:
                raise ValueError("Transcoded WAV audio payload was empty.")
            return wav_bytes
        finally:
            in_container.close()
    except Exception as exc:
        pyav_err = str(exc)

    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-sample_fmt",
            "s16",
            "-f",
            "wav",
            "pipe:1",
        ]
        proc = subprocess.run(cmd, input=audio_bytes, capture_output=True, timeout=20, check=False)
        if proc.returncode == 0 and len(proc.stdout) > 44:
            return proc.stdout

    raise SarvamUpstreamError(
        f"Unsupported or unreadable audio format ({pyav_err or 'unable to decode audio stream'}). "
        "Please record using WebM, OGG, WAV, MP3, or MP4.",
        status_code=415,
        code="UNSUPPORTED_AUDIO_FORMAT",
    )


def prepare_sarvam_stt_audio(
    *,
    audio_bytes: bytes,
    filename: str | None = None,
    content_type: str | None = None,
) -> PreparedAudio:
    """Normalize browser MIME parameters, verify content integrity, and convert if genuinely unsupported."""
    if not audio_bytes:
        raise SarvamUpstreamError("Recorded audio clip was empty.", status_code=400, code="EMPTY_AUDIO")

    sniffed_mime, obviously_invalid = sniff_audio_container(audio_bytes)
    if obviously_invalid:
        raise SarvamUpstreamError(
            "Uploaded file is not a valid audio recording.",
            status_code=415,
            code="UNSUPPORTED_AUDIO_FORMAT",
        )

    stripped_mime = strip_mime_parameters(content_type)
    ext = Path((filename or "").strip()).suffix.lower()
    ext_mime = _EXT_TO_MIME.get(ext, "")

    # 1. Binary container signature always wins over mislabeled MIME headers or missing content types
    effective_mime = sniffed_mime or ""
    if not effective_mime:
        if stripped_mime and stripped_mime != "application/octet-stream":
            effective_mime = stripped_mime
        elif ext_mime:
            effective_mime = ext_mime

    # 2. If container is already natively supported by Sarvam STT, keep original bytes untouched
    if effective_mime in SARVAM_STT_ALLOWED_MIME_TYPES and effective_mime != "application/octet-stream":
        return PreparedAudio(
            audio_bytes=audio_bytes,
            filename=ensure_filename_extension(filename, effective_mime),
            content_type=effective_mime,
            converted=False,
        )

    # 3. Genuinely unsupported container (e.g., audio/x-caf, audio/x-matroska, audio/3gpp, audio/basic):
    # transcode content reliably to 16kHz mono 16-bit PCM WAV (never simply rename extension).
    hint = None
    if effective_mime == "audio/x-caf" or ext == ".caf":
        hint = "caf"
    elif effective_mime == "audio/x-matroska" or ext in (".mka", ".mkv"):
        hint = "matroska"
    elif effective_mime == "audio/3gpp" or ext in (".3gp", ".3gpp"):
        hint = "3gp"
    elif effective_mime == "audio/basic" or ext == ".au":
        hint = "au"

    wav_bytes = convert_audio_to_wav(audio_bytes, source_hint=hint)
    logger.info("Converted unsupported audio (%s) to WAV (%d -> %d bytes)", effective_mime or "unknown", len(audio_bytes), len(wav_bytes))
    return PreparedAudio(
        audio_bytes=wav_bytes,
        filename=ensure_filename_extension(filename, "audio/wav"),
        content_type="audio/wav",
        converted=True,
    )
