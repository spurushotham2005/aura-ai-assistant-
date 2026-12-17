"""Safe SSRF-hardened webpage extraction powered by Jina Reader API (https://r.jina.ai/)."""

from __future__ import annotations

from typing import Any
from urllib.parse import urljoin

import httpx
from lxml import html as lxml_html

from app.core.config import Settings
from app.core.exceptions import (
    SearchNotConfiguredError,
    SearchUpstreamError,
    WebFetchError,
    sanitize_error_message,
)
from app.services.jina_client import JINA_READER_ENDPOINT, post_jina_json
from app.services.source_validator import (
    DnsResolver,
    extract_domain,
    score_source_reliability,
    validate_citation_url,
    validate_public_url,
    validate_url_syntax,
)

_ALLOWED_CONTENT_PREFIXES = (
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "text/markdown",
    "application/json",
)

_STRIP_XPATH = (
    "//script | //style | //noscript | //svg | //iframe | //canvas | "
    "//nav | //footer | //aside | //form"
)


def _first_meta(tree: lxml_html.HtmlElement, names: tuple[str, ...]) -> str:
    for name in names:
        vals = tree.xpath(
            f"//meta[translate(@name,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')='{name}' "
            f"or translate(@property,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')='{name}']/@content"
        )
        for val in vals:
            cleaned = " ".join(str(val).split()).strip()
            if cleaned:
                return cleaned
    return ""


def parse_html_article(raw_html: str, *, url: str) -> dict[str, Any]:
    """Extract clean readable title, metadata, and body text from raw HTML."""
    if not (raw_html or "").strip():
        return {
            "url": url,
            "title": extract_domain(url) or url,
            "description": "",
            "published_date": None,
            "content": "",
            "domain": extract_domain(url),
            "reliability": score_source_reliability(url),
            "char_count": 0,
        }

    tree = lxml_html.fromstring(raw_html)
    title_nodes = tree.xpath("//title/text()")
    og_title = _first_meta(tree, ("og:title", "twitter:title"))
    raw_title = " ".join(str(title_nodes[0]).split()) if title_nodes else ""
    title = (og_title or raw_title or extract_domain(url) or url)[:240]

    description = _first_meta(tree, ("description", "og:description", "twitter:description"))[:500]
    published_date = (
        _first_meta(
            tree,
            ("article:published_time", "og:published_time", "pubdate", "date", "dc.date"),
        )[:40]
        or None
    )

    for el in tree.xpath(_STRIP_XPATH):
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)

    article_nodes = tree.xpath("//article") or tree.xpath("//main") or tree.xpath("//body")
    target_node = article_nodes[0] if article_nodes else tree
    extracted_text = " ".join(target_node.text_content().split()).strip()

    return {
        "url": url,
        "title": title,
        "description": description,
        "published_date": published_date,
        "content": extracted_text[:16000],
        "domain": extract_domain(url),
        "reliability": score_source_reliability(url),
        "char_count": len(extracted_text),
    }


class WebContentExtractor:
    """Fetches clean webpage text via Jina Reader API while enforcing strict SSRF protections."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        dns_resolver: DnsResolver | None = None,
    ) -> None:
        self.settings = settings
        self._transport = transport
        self._dns_resolver = dns_resolver

    async def fetch_and_extract(
        self,
        url: str,
        *,
        max_bytes: int = 1_500_000,
        max_redirects: int = 4,
        timeout_seconds: float | None = None,
        max_retries: int = 1,
    ) -> dict[str, Any]:
        """Validate target URL against SSRF rules, then read clean content via Jina Reader API."""
        validate_url_syntax(url)

        if not self.settings.is_jina_configured:
            raise SearchNotConfiguredError(
                "Webpage reading via Jina Reader is unavailable because JINA_API_KEY is not configured on the backend."
            )

        validated_url = await validate_public_url(url, resolver=self._dns_resolver)
        effective_timeout = max(
            3.0,
            float(timeout_seconds)
            if timeout_seconds is not None and timeout_seconds > 0
            else float(self.settings.web_fetch_timeout_seconds),
        )

        try:
            payload = await post_jina_json(
                endpoint_url=JINA_READER_ENDPOINT,
                payload={"url": validated_url},
                settings=self.settings,
                transport=self._transport,
                max_retries=max(0, int(max_retries)),
                timeout_seconds=effective_timeout,
                extra_headers={
                    "X-Retain-Images": "none",
                    "X-Timeout": str(max(4, int(effective_timeout))),
                },
            )
        except SearchUpstreamError as exc:
            if exc.code == "WEB_ACCESS_DENIED":
                raise WebFetchError(
                    "This webpage requires authentication or blocks automated access. AURA never bypasses logins or restrictions.",
                    status_code=403,
                ) from exc
            if exc.status_code == 404:
                raise WebFetchError("The requested webpage was not found (HTTP 404).", status_code=404) from exc
            if exc.code in ("JINA_AUTH_ERROR", "JINA_RATE_LIMIT"):
                raise
            raise WebFetchError(exc.message, status_code=exc.status_code) from exc

        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        if not isinstance(data, dict):
            raise WebFetchError("Jina Reader returned an empty response for this webpage.", status_code=502)

        final_url = str(data.get("url") or validated_url).strip()
        if not validate_citation_url(final_url):
            raise WebFetchError(
                "Target webpage redirected to an unsafe or private address and was blocked.",
                status_code=400,
            )

        raw_content = str(data.get("content") or "").strip()
        if not raw_content:
            raise WebFetchError(
                "No readable text could be extracted from this webpage via Jina Reader.",
                status_code=422,
            )

        # Clean whitespace gently while keeping paragraph boundaries
        bounded_content = raw_content[:16000]
        title = " ".join(str(data.get("title") or extract_domain(final_url) or final_url).split())[:240]
        description = " ".join(str(data.get("description") or "").split())[:500]
        if not description:
            description = " ".join(bounded_content.split())[:280]
        pub_date = str(
            data.get("publishedTime") or data.get("published_date") or ""
        ).strip()[:40] or None

        return {
            "url": final_url,
            "final_url": final_url,
            "title": title,
            "description": description,
            "published_date": pub_date,
            "content": bounded_content,
            "domain": extract_domain(final_url),
            "reliability": score_source_reliability(final_url),
            "char_count": len(raw_content),
            "provider": "jina",
        }

    async def fetch_direct_html(
        self,
        url: str,
        *,
        max_bytes: int = 1_500_000,
        max_redirects: int = 4,
    ) -> dict[str, Any]:
        """Direct SSRF-hardened HTTP fetch with manual redirect-hop verification (for direct fallback/tests)."""
        current_url = url
        timeout = httpx.Timeout(self.settings.web_fetch_timeout_seconds)

        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
            transport=self._transport,
        ) as client:
            response: httpx.Response | None = None
            for _hop in range(max_redirects + 1):
                current_url = await validate_public_url(
                    current_url,
                    resolver=self._dns_resolver,
                )
                try:
                    response = await client.get(
                        current_url,
                        headers={
                            "User-Agent": "AURA-Research-Assistant/1.0 (+https://aura.local)",
                            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
                        },
                    )
                except httpx.TimeoutException as exc:
                    raise WebFetchError(
                        f"Timed out trying to reach '{extract_domain(current_url) or current_url}'.",
                        status_code=504,
                    ) from exc
                except httpx.HTTPError as exc:
                    safe_detail = sanitize_error_message(str(exc))
                    raise WebFetchError(
                        f"Could not connect to webpage: {safe_detail}",
                        status_code=502,
                    ) from exc

                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location", "").strip()
                    if not location:
                        raise WebFetchError("Webpage returned an empty redirect target.", status_code=502)
                    current_url = urljoin(current_url, location)
                    continue
                break
            else:
                raise WebFetchError("Webpage exceeded the maximum allowed number of redirects.", status_code=400)

        assert response is not None
        if response.status_code in (401, 403):
            raise WebFetchError(
                "This webpage requires authentication or blocks automated access. AURA never bypasses logins or restrictions.",
                status_code=403,
            )
        if response.status_code == 404:
            raise WebFetchError("The requested webpage was not found (HTTP 404).", status_code=404)
        if response.status_code >= 400:
            raise WebFetchError(
                f"Webpage returned HTTP {response.status_code} and could not be summarized.",
                status_code=502,
            )

        ctype = (response.headers.get("content-type") or "text/html").split(";", 1)[0].strip().lower()
        if not any(ctype.startswith(prefix) for prefix in _ALLOWED_CONTENT_PREFIXES):
            raise WebFetchError(
                f"Unsupported webpage content type '{ctype}'. Upload binary documents via the Document Library instead.",
                status_code=415,
            )

        raw_bytes = response.content[:max_bytes]
        decoded = raw_bytes.decode(response.encoding or "utf-8", errors="replace")

        if ctype in ("text/plain", "text/markdown", "application/json"):
            cleaned = " ".join(decoded.split()).strip()
            return {
                "url": current_url,
                "final_url": current_url,
                "title": extract_domain(current_url) or current_url,
                "description": cleaned[:260],
                "published_date": None,
                "content": cleaned[:16000],
                "domain": extract_domain(current_url),
                "reliability": score_source_reliability(current_url),
                "char_count": len(cleaned),
            }

        parsed = parse_html_article(decoded, url=current_url)
        parsed["final_url"] = current_url
        parsed["url"] = current_url
        if not parsed.get("content"):
            raise WebFetchError(
                "No readable text could be extracted from this webpage.",
                status_code=422,
            )
        return parsed
