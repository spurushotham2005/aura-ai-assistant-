"""Domain exceptions and secret-safe error formatting for AURA AI."""

from __future__ import annotations

import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

_SECRET_PATTERNS = [
    (re.compile(r"gsk_[A-Za-z0-9_\-]{10,}"), "[REDACTED]"),
    (re.compile(r"tvly-[A-Za-z0-9_\-]{8,}"), "[REDACTED]"),
    (re.compile(r"re_[A-Za-z0-9_\-]{12,}"), "[REDACTED]"),
    (re.compile(r"GOCSPX-[A-Za-z0-9_\-]{10,}"), "[REDACTED]"),
    (re.compile(r"AC[a-f0-9]{32}"), "[REDACTED]"),
    (re.compile(r"\bjina_(?!configured\b|timeout\b|enabled\b)[A-Za-z0-9_\-]{10,}"), "[REDACTED]"),
    (re.compile(r"\bsk[-_][A-Za-z0-9_\-]{10,}"), "[REDACTED]"),
    (re.compile(r"\bsarvam_(?!configured\b|timeout\b|stt_model\b|tts_model\b|default_speaker\b)[A-Za-z0-9_\-]{10,}"), "[REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), "[REDACTED]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9_\-\.]{10,}", re.IGNORECASE), "[REDACTED]"),
    (re.compile(r"(api-subscription-key\s*[:=]\s*)\S+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(api[_\s-]*key\s*[:=]\s*)[A-Za-z0-9_\-]{8,}", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(postgres(?:ql)?(?:\+[a-z0-9_]+)?://)[^/\s]+@", re.IGNORECASE), r"\1[REDACTED]@"),
    (re.compile(r"(DATABASE_URL\s*[:=]\s*)\S+", re.IGNORECASE), r"\1[REDACTED]"),
]


def sanitize_error_message(message: str) -> str:
    """Scrub API keys or bearer tokens before surfacing errors to API clients."""
    cleaned = message
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


class AuraError(Exception):
    """Base application exception mapped to structured JSON errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "AURA_ERROR",
        status_code: int = 400,
        details: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = sanitize_error_message(message)
        self.code = code
        self.status_code = status_code
        self.details = details or {}
        self.headers = headers or {}


class GroqNotConfiguredError(AuraError):
    """Raised when a Groq API call is attempted without a configured GROQ_API_KEY."""

    def __init__(self) -> None:
        super().__init__(
            "Groq API key is not configured on the backend. Add GROQ_API_KEY to your .env file and restart the server.",
            code="GROQ_NOT_CONFIGURED",
            status_code=503,
        )


class GroqUpstreamError(AuraError):
    """Raised when the Groq API returns an error or network failure."""

    def __init__(self, detail: str, *, status_code: int = 502, code: str = "GROQ_UPSTREAM_ERROR") -> None:
        super().__init__(
            sanitize_error_message(detail),
            code=code,
            status_code=status_code,
        )


class GroqRateLimitError(GroqUpstreamError):
    """Raised when Groq rate or token-per-minute limits cannot be cleared after retries."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=429, code="GROQ_RATE_LIMIT")


class SarvamNotConfiguredError(AuraError):
    """Raised when Sarvam AI is requested without a configured SARVAM_API_KEY."""

    def __init__(self, feature: str = "Sarvam AI") -> None:
        super().__init__(
            f"{feature} is unavailable because SARVAM_API_KEY is not configured on the backend. Add SARVAM_API_KEY to your .env file and restart the server.",
            code="SARVAM_NOT_CONFIGURED",
            status_code=503,
        )


class SarvamUpstreamError(AuraError):
    """Raised when Sarvam Chat, STT, TTS, or LID returns an error or network failure."""

    def __init__(self, detail: str, *, status_code: int = 502, code: str = "SARVAM_UPSTREAM_ERROR") -> None:
        super().__init__(
            sanitize_error_message(detail),
            code=code,
            status_code=status_code,
        )


class SarvamRateLimitError(SarvamUpstreamError):
    """Raised when Sarvam rate limits persist after retries."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=429, code="SARVAM_RATE_LIMIT")


class PollinationsNotConfiguredError(AuraError):
    """Raised when image generation is requested without a configured POLLINATIONS_API_KEY."""

    def __init__(self) -> None:
        super().__init__(
            "Image generation is unavailable because POLLINATIONS_API_KEY is not configured on the backend. Add POLLINATIONS_API_KEY to your .env file and restart the server.",
            code="POLLINATIONS_NOT_CONFIGURED",
            status_code=503,
        )


class PollinationsUpstreamError(AuraError):
    """Raised when Pollinations AI returns an auth, credits, parameter, or upstream error."""

    def __init__(self, detail: str, *, status_code: int = 502, code: str = "POLLINATIONS_UPSTREAM_ERROR") -> None:
        super().__init__(
            sanitize_error_message(detail),
            code=code,
            status_code=status_code,
        )


class PollinationsRateLimitError(PollinationsUpstreamError):
    """Raised when Pollinations AI rate limits persist after retries."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=429, code="POLLINATIONS_RATE_LIMIT")


class UnsupportedProviderError(AuraError):
    """Raised when a caller specifies an unknown AI provider."""

    def __init__(self, provider: str) -> None:
        super().__init__(
            f"Unsupported AI provider '{provider}'. Choose 'groq' or 'sarvam'.",
            code="UNSUPPORTED_PROVIDER",
            status_code=400,
        )


class SearchNotConfiguredError(AuraError):
    """Raised when live search or webpage reading is requested without JINA_API_KEY."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            message
            or "Live web search and webpage reading are unavailable because JINA_API_KEY is not configured on the backend.",
            code="SEARCH_NOT_CONFIGURED",
            status_code=503,
        )


class SearchUpstreamError(AuraError):
    """Raised when Jina AI search/reader encounters a timeout, auth error, rate limit, or failure."""

    def __init__(self, detail: str, *, status_code: int = 502, code: str = "SEARCH_UPSTREAM_ERROR") -> None:
        super().__init__(
            sanitize_error_message(detail),
            code=code,
            status_code=status_code,
        )


class WebFetchError(AuraError):
    """Raised when a URL fails SSRF security validation or cannot be fetched safely."""

    def __init__(self, message: str, *, status_code: int = 400, code: str = "WEB_FETCH_ERROR") -> None:
        super().__init__(sanitize_error_message(message), code=code, status_code=status_code)


class RateLimitExceededError(AuraError):
    """Raised when a client exceeds the per-minute web research limit."""

    def __init__(self, message: str = "Research rate limit reached. Please wait a few seconds and retry.") -> None:
        super().__init__(message, code="RATE_LIMIT_EXCEEDED", status_code=429)


class ResourceNotFoundError(AuraError):
    """Raised when a requested conversation, document, or item does not exist."""

    def __init__(self, resource: str, resource_id: str) -> None:
        super().__init__(
            f"{resource} '{resource_id}' was not found.",
            code="NOT_FOUND",
            status_code=404,
        )


class FileProcessingError(AuraError):
    """Raised when an uploaded file cannot be accepted or parsed."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message, code="FILE_PROCESSING_ERROR", status_code=status_code)


class UnauthorizedError(AuraError):
    """Raised when authentication is missing, expired, or invalid."""

    def __init__(self, message: str = "Authentication required.", *, code: str = "UNAUTHORIZED") -> None:
        super().__init__(message, code=code, status_code=401)


class ForbiddenError(AuraError):
    """Raised when a user lacks required permissions or their account is restricted."""

    def __init__(self, message: str = "You do not have permission to access this resource.", *, code: str = "FORBIDDEN") -> None:
        super().__init__(message, code=code, status_code=403)


class ConflictError(AuraError):
    """Raised on duplicate email, phone, or identity registration conflicts."""

    def __init__(self, message: str, *, code: str = "CONFLICT") -> None:
        super().__init__(message, code=code, status_code=409)


def register_exception_handlers(app: FastAPI) -> None:
    """Attach standardized JSON error handlers to the FastAPI app."""

    @app.exception_handler(AuraError)
    async def handle_aura_error(_request: Request, exc: AuraError) -> JSONResponse:
        error_payload: dict[str, object] = {"code": exc.code, "message": exc.message}
        if exc.details:
            error_payload["details"] = exc.details
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": error_payload},
            headers=exc.headers or None,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        safe_msg = sanitize_error_message(str(exc)) or "An unexpected server error occurred."
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_SERVER_ERROR", "message": safe_msg}},
        )
