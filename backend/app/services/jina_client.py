"""Shared async HTTP helper for Jina Search (s.jina.ai) and Jina Reader (r.jina.ai)."""

from __future__ import annotations

import asyncio
import weakref
from typing import Any

import httpx

from app.core.config import Settings
from app.core.exceptions import (
    SearchNotConfiguredError,
    SearchUpstreamError,
    sanitize_error_message,
)

JINA_SEARCH_ENDPOINT = "https://s.jina.ai/"
JINA_READER_ENDPOINT = "https://r.jina.ai/"

# Reuse keep-alive HTTPS connections per running event loop to eliminate repeated TLS handshakes.
_LOOP_CLIENTS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = weakref.WeakKeyDictionary()


def _get_shared_jina_client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    client = _LOOP_CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=45.0),
            follow_redirects=True,
        )
        _LOOP_CLIENTS[loop] = client
    return client


async def post_jina_json(
    *,
    endpoint_url: str,
    payload: dict[str, Any],
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
    max_retries: int = 1,
    extra_headers: dict[str, str] | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Execute an authenticated POST request against Jina AI with retries and secret redaction."""
    if not settings.is_jina_configured:
        raise SearchNotConfiguredError()

    headers = {
        "Authorization": f"Bearer {settings.jina_api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "AURA-Research-Assistant/1.0",
    }
    if extra_headers:
        headers.update(extra_headers)

    effective_timeout = (
        float(timeout_seconds)
        if timeout_seconds is not None and timeout_seconds > 0
        else float(settings.jina_timeout_seconds)
    )
    timeout = httpx.Timeout(effective_timeout)
    last_exc: Exception | None = None

    for attempt in range(max_retries + 1):
        try:
            if transport is not None:
                async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
                    response = await client.post(endpoint_url, json=payload, headers=headers)
            else:
                client = _get_shared_jina_client()
                response = await client.post(endpoint_url, json=payload, headers=headers, timeout=timeout)
        except httpx.TimeoutException as exc:
            last_exc = exc
            if attempt < max_retries:
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
            raise SearchUpstreamError(
                "Jina AI request timed out waiting for a live response. Please try again shortly.",
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            last_exc = exc
            if attempt < max_retries:
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
            safe_detail = sanitize_error_message(str(exc))
            raise SearchUpstreamError(
                f"Jina AI network request failed: {safe_detail}",
                status_code=502,
            ) from exc

        if response.status_code in (401, 403):
            # Distinguish invalid API key vs upstream page access block cleanly
            body_lower = (response.text or "").lower()
            if "api key" in body_lower or "unauthorized" in body_lower or "authentication" in body_lower or endpoint_url == JINA_SEARCH_ENDPOINT:
                raise SearchUpstreamError(
                    "Jina AI rejected the configured JINA_API_KEY. Please verify JINA_API_KEY in your backend .env configuration.",
                    status_code=502,
                    code="JINA_AUTH_ERROR",
                )
            raise SearchUpstreamError(
                "Target webpage rejected automated access (HTTP 401/403). AURA never bypasses logins or access controls.",
                status_code=403,
                code="WEB_ACCESS_DENIED",
            )

        if response.status_code == 429:
            if attempt < max_retries:
                await asyncio.sleep(0.8 * (attempt + 1))
                continue
            raise SearchUpstreamError(
                "Jina AI rate limit reached. Please wait a few seconds and retry.",
                status_code=429,
                code="JINA_RATE_LIMIT",
            )

        if response.status_code >= 500:
            if attempt < max_retries:
                await asyncio.sleep(0.6 * (attempt + 1))
                continue
            detail = sanitize_error_message(response.text[:240])
            raise SearchUpstreamError(
                f"Jina AI upstream service returned HTTP {response.status_code}: {detail}",
                status_code=502,
            )

        if response.status_code >= 400:
            detail = sanitize_error_message(response.text[:260])
            raise SearchUpstreamError(
                f"Jina AI request could not be completed (HTTP {response.status_code}): {detail}",
                status_code=response.status_code if response.status_code in (400, 404, 422) else 502,
            )

        try:
            parsed = response.json()
        except ValueError as exc:
            raise SearchUpstreamError(
                "Jina AI returned an unexpected non-JSON response.",
                status_code=502,
            ) from exc

        if not isinstance(parsed, dict):
            raise SearchUpstreamError(
                "Jina AI returned a malformed response payload.",
                status_code=502,
            )
        return parsed

    safe_detail = sanitize_error_message(str(last_exc or "unknown error"))
    raise SearchUpstreamError(f"Jina AI request failed: {safe_detail}", status_code=502)
