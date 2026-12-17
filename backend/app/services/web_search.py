"""Live multi-source internet search powered by Jina Search API (https://s.jina.ai/)."""

from __future__ import annotations

import time
from collections import deque
from typing import Any

import httpx

from app.core.config import Settings
from app.core.exceptions import RateLimitExceededError, SearchNotConfiguredError
from app.services.jina_client import JINA_SEARCH_ENDPOINT, post_jina_json
from app.services.source_validator import (
    extract_domain,
    normalize_url,
    score_source_reliability,
    validate_citation_url,
)

_RELIABILITY_WEIGHT = {
    "high": 0.14,
    "standard": 0.0,
    "low": -0.08,
}


class JinaSearchService:
    """Executes real-time multi-source web searches securely via Jina Search API."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._transport = transport
        self._request_times: deque[float] = deque()
        self._search_cache: dict[tuple[str, int, str, bool], tuple[float, list[dict[str, Any]]]] = {}
        self._cache_ttl_seconds = 120.0
        self._cache_max_entries = 64

    @property
    def is_configured(self) -> bool:
        return self.settings.is_jina_configured

    def _enforce_rate_limit(self) -> None:
        now = time.monotonic()
        cutoff = now - 60.0
        while self._request_times and self._request_times[0] < cutoff:
            self._request_times.popleft()
        limit = max(1, int(self.settings.research_rate_limit_rpm))
        if len(self._request_times) >= limit:
            raise RateLimitExceededError(
                f"Live web search limit ({limit} requests/min) reached. Please wait a moment and retry."
            )
        self._request_times.append(now)

    async def search(
        self,
        query: str,
        *,
        max_results: int | None = None,
        search_depth: str = "basic",
        include_raw_content: bool = False,
        timeout_seconds: float | None = None,
        max_retries: int = 1,
    ) -> list[dict[str, Any]]:
        """Query Jina Search API (s.jina.ai) and return validated, deduplicated, ranked results."""
        cleaned_query = " ".join((query or "").strip().split())
        if not cleaned_query:
            return []

        if not self.is_configured:
            raise SearchNotConfiguredError()

        capped_results = max(
            1,
            min(8, int(max_results or self.settings.max_search_results)),
        )
        cache_key = (cleaned_query.lower(), capped_results, search_depth, bool(include_raw_content))
        if self._transport is None:
            now_mono = time.monotonic()
            cached = self._search_cache.get(cache_key)
            if cached is not None and (now_mono - cached[0]) < self._cache_ttl_seconds:
                return [dict(item) for item in cached[1]]

        self._enforce_rate_limit()

        effective_timeout = max(
            5.0,
            float(timeout_seconds) if timeout_seconds is not None and timeout_seconds > 0 else 12.0,
        )

        extra_headers = {
            "X-Retain-Images": "none",
            "X-Timeout": str(max(5, int(effective_timeout))),
        }
        if not include_raw_content:
            # Fast SERP + snippets from s.jina.ai (~2-3s); selected top pages are read cleanly via r.jina.ai
            extra_headers["X-Respond-With"] = "no-content"

        payload = await post_jina_json(
            endpoint_url=JINA_SEARCH_ENDPOINT,
            payload={"q": cleaned_query[:400]},
            settings=self.settings,
            transport=self._transport,
            max_retries=max(0, int(max_retries)),
            timeout_seconds=effective_timeout,
            extra_headers=extra_headers,
        )

        raw_results = payload.get("data")
        if raw_results is None:
            raw_results = payload.get("results") or []
        if isinstance(raw_results, dict):
            raw_results = [raw_results]
        if not isinstance(raw_results, list):
            raw_results = []

        seen_urls: set[str] = set()
        normalized: list[dict[str, Any]] = []
        total = max(1, len(raw_results))

        for pos, item in enumerate(raw_results):
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not validate_citation_url(url):
                continue
            norm_url = normalize_url(url)
            if norm_url in seen_urls:
                continue
            seen_urls.add(norm_url)

            title = " ".join(str(item.get("title") or extract_domain(url) or url).split())[:220]
            content_text = " ".join(str(item.get("content") or "").split())[:3500]
            desc_text = " ".join(str(item.get("description") or "").split())
            snippet = (desc_text or content_text)[:900]
            pub_date = str(
                item.get("publishedTime")
                or item.get("published_date")
                or item.get("date")
                or ""
            ).strip()[:40]
            reliability = score_source_reliability(url)
            # Preserve Jina relevance order with modest reliability weighting
            base_score = float(item.get("score") or (1.0 - (pos / (total + 1)) * 0.4))
            ranked_score = base_score + _RELIABILITY_WEIGHT.get(reliability, 0.0)

            normalized.append(
                {
                    "title": title,
                    "url": url,
                    "snippet": snippet,
                    "raw_content": content_text,
                    "content": content_text or snippet,
                    "published_date": pub_date or None,
                    "domain": extract_domain(url),
                    "reliability": reliability,
                    "score": round(ranked_score, 4),
                    "query": cleaned_query,
                    "provider": "jina",
                }
            )

        normalized.sort(key=lambda r: -float(r.get("score") or 0.0))
        final_results = normalized[:capped_results]
        if self._transport is None and final_results:
            now_mono = time.monotonic()
            if len(self._search_cache) >= self._cache_max_entries:
                oldest_key = min(self._search_cache, key=lambda k: self._search_cache[k][0])
                self._search_cache.pop(oldest_key, None)
            self._search_cache[cache_key] = (now_mono, [dict(item) for item in final_results])
        return final_results


# Backwards-compatible alias for earlier imports
TavilySearchService = JinaSearchService
