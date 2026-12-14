"""Citation normalization, verification, and Markdown reference formatting."""

from __future__ import annotations

from typing import Any

from app.services.source_validator import (
    extract_domain,
    normalize_url,
    score_source_reliability,
    validate_citation_url,
)


def build_citations(sources: list[dict[str, Any]], *, max_citations: int = 8) -> list[dict[str, Any]]:
    """Deduplicate and index validated retrieved sources into clickable UI/report citations."""
    seen: set[str] = set()
    citations: list[dict[str, Any]] = []

    for src in sources:
        url = str(src.get("url") or "").strip()
        if not validate_citation_url(url):
            continue
        norm = normalize_url(url)
        if norm in seen:
            continue
        seen.add(norm)

        idx = len(citations) + 1
        title = " ".join(str(src.get("title") or extract_domain(url) or url).split())[:220]
        desc = " ".join(str(src.get("snippet") or src.get("description") or "").split())[:340]
        pub_date = src.get("published_date") or None

        citations.append(
            {
                "index": idx,
                "title": title,
                "url": url,
                "description": desc,
                "published_date": pub_date,
                "domain": src.get("domain") or extract_domain(url),
                "reliability": src.get("reliability") or score_source_reliability(url),
            }
        )
        if len(citations) >= max_citations:
            break

    return citations


def format_references_markdown(citations: list[dict[str, Any]]) -> str:
    """Format verified citations into clean Markdown links."""
    if not citations:
        return ""
    lines = ["### Sources & References"]
    for c in citations:
        date_note = f" *(Published: {c['published_date']})*" if c.get("published_date") else ""
        desc_note = f" — {c['description']}" if c.get("description") else ""
        lines.append(f"{c['index']}. [{c['title']}]({c['url']}){date_note}{desc_note}")
    return "\n".join(lines)


def ensure_references_section(report_markdown: str, citations: list[dict[str, Any]]) -> str:
    """Append verified references only if citations exist and URLs are missing from the text."""
    if not citations:
        return report_markdown
    body = (report_markdown or "").rstrip()
    missing = [c for c in citations if c["url"] not in body]
    if not missing:
        return body
    return f"{body}\n\n{format_references_markdown(citations)}"
