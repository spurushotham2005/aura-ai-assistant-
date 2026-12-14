"""URL validation, SSRF defense, DNS/IP inspection, and source reliability helpers."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse, urlunparse

from app.core.exceptions import WebFetchError

DnsResolver = Callable[[str], Awaitable[list[str]]]

_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
    "metadata.goog",
}

_HIGH_RELIABILITY_EXACT = {
    "arxiv.org",
    "developer.mozilla.org",
    "docs.python.org",
    "react.dev",
    "angular.dev",
    "fastapi.tiangolo.com",
    "postgresql.org",
    "mysql.com",
    "github.com",
    "wikipedia.org",
    "en.wikipedia.org",
    "rfc-editor.org",
    "w3.org",
    "ieee.org",
    "acm.org",
    "nist.gov",
    "nature.com",
    "science.org",
    "huggingface.co",
    "openai.com",
    "anthropic.com",
    "console.groq.com",
    "docs.tavily.com",
}


def extract_domain(url: str) -> str:
    """Return clean lowercase hostname without leading 'www.'."""
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def normalize_url(url: str) -> str:
    """Normalize scheme, host case, and fragment for clean URL deduplication."""
    parsed = urlparse((url or "").strip())
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    return urlunparse((scheme, netloc, path, "", parsed.query, ""))


def is_ip_public(ip_str: str) -> bool:
    """Return True strictly when an IPv4/IPv6 address is globally routable."""
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return False

    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped

    return bool(
        ip_obj.is_global
        and not ip_obj.is_private
        and not ip_obj.is_loopback
        and not ip_obj.is_link_local
        and not ip_obj.is_multicast
        and not ip_obj.is_reserved
        and not ip_obj.is_unspecified
    )


def validate_url_syntax(url: str) -> str:
    """Validate URL syntax, length, HTTP(S) scheme, and absence of local/unsafe host patterns."""
    cleaned = (url or "").strip()
    if not cleaned or len(cleaned) > 2048:
        raise WebFetchError("Please provide a valid HTTP or HTTPS URL (up to 2048 characters).")

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise WebFetchError("Only public http:// and https:// URLs are permitted.")

    if parsed.username or parsed.password:
        raise WebFetchError("URLs containing embedded credentials are not allowed.")

    host = (parsed.hostname or "").lower()
    if not host:
        raise WebFetchError("URL must contain a valid domain hostname.")

    if (
        host in _BLOCKED_HOSTNAMES
        or host.endswith(".local")
        or host.endswith(".internal")
        or host.endswith(".localhost")
    ):
        raise WebFetchError("Local network and internal hostnames are blocked for security.")

    # Direct IP literal check before DNS lookup
    try:
        ip_literal = ipaddress.ip_address(host)
    except ValueError:
        ip_literal = None

    if ip_literal is not None and not is_ip_public(str(ip_literal)):
        raise WebFetchError("Private, loopback, or reserved IP addresses are blocked for security.")

    return cleaned


def validate_citation_url(url: str) -> bool:
    """Return True if a search citation URL passes basic public HTTP(S) validation."""
    try:
        validate_url_syntax(url)
        return True
    except WebFetchError:
        return False


async def default_dns_resolver(hostname: str) -> list[str]:
    """Resolve hostname to unique IP strings via asyncio thread pool."""
    infos = await asyncio.to_thread(
        socket.getaddrinfo,
        hostname,
        None,
        proto=socket.IPPROTO_TCP,
    )
    ips: list[str] = []
    for _family, _type, _proto, _canon, sockaddr in infos:
        if sockaddr and sockaddr[0]:
            ip_val = str(sockaddr[0]).split("%", 1)[0]
            if ip_val not in ips:
                ips.append(ip_val)
    return ips


async def validate_public_url(
    url: str,
    *,
    resolver: DnsResolver | None = None,
) -> str:
    """Full SSRF defense: validate URL syntax, resolve DNS, and enforce public routable IPs."""
    cleaned = validate_url_syntax(url)
    host = (urlparse(cleaned).hostname or "").lower()

    # If host is already an IP literal, validate_url_syntax already checked is_ip_public
    try:
        ipaddress.ip_address(host)
        return cleaned
    except ValueError:
        pass

    resolve_fn = resolver or default_dns_resolver
    try:
        resolved_ips = await resolve_fn(host)
    except OSError as exc:
        raise WebFetchError(f"Could not resolve hostname '{host}': DNS lookup failed.") from exc

    if not resolved_ips:
        raise WebFetchError(f"Hostname '{host}' did not resolve to any reachable IP address.")

    for ip_str in resolved_ips:
        if not is_ip_public(ip_str):
            raise WebFetchError(
                "Target website resolves to a private or restricted network address and was blocked."
            )

    return cleaned


def score_source_reliability(url: str) -> str:
    """Classify domain reliability conservatively for prioritizing trustworthy sources."""
    parsed = urlparse((url or "").strip())
    domain = extract_domain(url)
    if not domain:
        return "standard"

    if (
        domain in _HIGH_RELIABILITY_EXACT
        or domain.endswith(".gov")
        or domain.endswith(".edu")
        or domain.startswith("docs.")
        or domain.startswith("developer.")
    ):
        return "high"

    if parsed.scheme.lower() != "https":
        return "low"

    return "standard"
