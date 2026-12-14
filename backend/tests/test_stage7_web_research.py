"""Stage 7 automated tests: Jina Search (s.jina.ai), Jina Reader (r.jina.ai), SSRF defense, Deep Research, and History."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import (
    RateLimitExceededError,
    SearchNotConfiguredError,
    SearchUpstreamError,
    WebFetchError,
    sanitize_error_message,
)
from app.main import create_app
from app.services.groq_client import StreamToken
from app.services.source_validator import validate_public_url
from app.services.web_extractor import WebContentExtractor, parse_html_article
from app.services.web_search import JinaSearchService
from conftest import authenticate_test_client


class Stage7FakeGroq:
    """Deterministic async Groq test double supporting both stream_chat and complete_json."""

    def __init__(self, response_text: str | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.response_text = response_text

    @property
    def is_configured(self) -> bool:
        return True

    async def stream_chat(self, *, messages, model=None, temperature=0.35, max_tokens=1024):
        self.calls.append({"kind": "stream", "messages": messages, "model": model})
        sys_prompt = messages[0]["content"] if messages else ""
        if self.response_text is not None:
            reply = self.response_text
        elif "## 1. Executive Summary" in sys_prompt:
            reply = (
                "## 1. Executive Summary\n"
                "Retrieved Jina AI findings indicate strong progress in open-weight reasoning [1] and cloud deployment efficiency [2].\n\n"
                "## 2. Introduction\nScope covers recent benchmarks and architecture trade-offs [1].\n\n"
                "## 3. Key Findings\n- Finding A grounded in primary docs [1]\n- Finding B corroborated across benchmarks [2]\n\n"
                "## 4. Detailed Analysis\n**Retrieved Findings:** Performance improved by 24% [1].\n**AURA Analysis:** Teams benefit from hybrid routing.\n\n"
                "## 5. Comparisons\n| Engine | Latency | License |\n| --- | --- | --- |\n| Stack A | Low | Open |\n| Stack B | Medium | Commercial |\n\n"
                "## 6. Limitations\nPublic benchmarks vary by hardware; enterprise SLA details were unavailable.\n\n"
                "## 7. Conclusion\nAdopt multi-source verification before production rollouts [1][2].\n\n"
                "## 8. References\n"
                "[1] Official AI Docs — https://docs.python.org/3/whatsnew/3.13.html\n"
                "[2] ArXiv Benchmark Paper — https://arxiv.org/abs/2501.00001"
            )
        elif "Webpage Intelligence Analyst" in sys_prompt:
            reply = (
                "### Overview\nThe Jina Reader extraction explains AURA clean webpage analysis [1].\n\n"
                "### Key Takeaways\n- Clean Markdown extracted safely via Jina Reader.\n\n"
                "### Direct Answer & Analysis\nVerified non-empty text grounded in retrieved URL [1].\n\n"
                "### Source Attribution\nGrounded strictly in the fetched page [1]."
            )
        elif "Comparison Engine" in sys_prompt:
            reply = (
                "### Quick Verdict\nFastAPI excels in async Python microservices while Django shines for batteries-included portals [1][2].\n\n"
                "### Comparison Table\n| Framework | Async Native | Learning Curve |\n| --- | --- | --- |\n| FastAPI | Yes | Low |\n| Django | Partial | Medium |\n"
            )
        else:
            reply = (
                "**Retrieved Web Findings:** Python 3.13 introduced experimental free-threaded mode and JIT improvements [1][2].\n\n"
                "**AURA Analysis:** Both official release notes [1] and community guides [2] align on incremental adoption."
            )

        yield StreamToken(delta=reply[:60])
        yield StreamToken(delta=reply[60:])
        yield StreamToken(delta="", prompt_tokens=180, completion_tokens=140, is_final=True)

    async def complete_json(self, *, messages, model=None, temperature=0.0, max_tokens=220):
        self.calls.append({"kind": "json", "messages": messages, "model": model})
        sys_prompt = messages[0]["content"] if messages else ""
        if "agent_id" in sys_prompt:
            return json.dumps(
                {
                    "agent_id": "research",
                    "collaborate_with": None,
                    "reason": "Live web research intent detected",
                }
            )
        return json.dumps(
            {
                "sub_questions": [
                    "latest benchmarks open weight AI 2026",
                    "open weight vs proprietary AI deployment trade-offs",
                    "limitations hardware memory constraints",
                ]
            }
        )

    async def close(self) -> None:
        return None


def _parse_sse_events(body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for raw_frame in body.strip().split("\n\n"):
        if not raw_frame.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for line in raw_frame.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


async def _public_dns_resolver(_host: str) -> list[str]:
    return ["93.184.216.34"]


async def _private_dns_resolver(_host: str) -> list[str]:
    return ["10.0.0.42"]


def _build_stage7_settings(tmp_path: Path, *, jina_key: str = "jina_test_dummy_token_0001") -> Settings:
    settings = Settings(
        APP_ENV="test",
        GROQ_API_KEY="gsk_dummy_unit_test_secret_1234",
        JINA_API_KEY=jina_key,
        DATABASE_PATH=str(tmp_path / "stage7_test.db"),
        UPLOAD_DIR=str(tmp_path / "uploads"),
        MAX_SEARCH_RESULTS=4,
        RESEARCH_RATE_LIMIT_RPM=20,
    )
    if jina_key == "":
        settings.jina_api_key = ""
    return settings


def test_secret_redaction_and_unconfigured_jina_behavior(test_client) -> None:
    client, _app, _fake_groq = test_client

    # Verify Jina Bearer/token secrets are redacted before leaving backend
    raw_err = "POST https://s.jina.ai/ failed Authorization: Bearer jina_secret12345abcde with api_key=jina_anothersecret"
    redacted = sanitize_error_message(raw_err)
    assert "jina_secret12345abcde" not in redacted
    assert "jina_anothersecret" not in redacted
    assert "[REDACTED]" in redacted

    status_res = client.get("/api/research/status")
    assert status_res.status_code == 200
    assert status_res.json()["jina_configured"] is False
    assert status_res.json()["provider"] == "jina"

    health_res = client.get("/api/health")
    assert health_res.status_code == 200
    assert health_res.json()["jina_configured"] is False

    # Running live search SSE without JINA_API_KEY returns honest SEARCH_NOT_CONFIGURED error
    sse_res = client.post(
        "/api/research/run",
        json={"query": "Latest AI agent frameworks", "mode": "web_search"},
    )
    assert sse_res.status_code == 200
    events = _parse_sse_events(sse_res.text)
    err_events = [data for name, data in events if name == "error"]
    assert len(err_events) == 1
    assert err_events[0]["code"] == "SEARCH_NOT_CONFIGURED"
    assert "JINA_API_KEY" in err_events[0]["message"]

    # URL reading without JINA_API_KEY also produces helpful 503 error
    url_res = client.post(
        "/api/research/summarize-url",
        json={"url": "https://example.com"},
    )
    assert url_res.status_code == 503
    assert "JINA_API_KEY" in url_res.json()["error"]["message"]


@pytest.mark.asyncio
async def test_ssrf_defense_redirect_blocking_and_auth_refusal(tmp_path: Path) -> None:
    settings = _build_stage7_settings(tmp_path)

    blocked_urls = [
        "http://localhost:8000/api/health",
        "http://127.0.0.1:5173/",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.10/router",
        "http://10.0.0.1/secret",
        "http://[::1]:8080/",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "http://admin:secret@example.com/",
        "https://printer.local/status",
    ]
    for bad in blocked_urls:
        with pytest.raises(WebFetchError):
            await validate_public_url(bad, resolver=_public_dns_resolver)

    # Host resolving to internal IP via DNS must fail even if hostname looks public
    with pytest.raises(WebFetchError):
        await validate_public_url("https://rebind.attacker.example/data", resolver=_private_dns_resolver)

    # Direct redirect from public URL to cloud metadata IP must be blocked on redirect hop
    async def redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"Location": "http://169.254.169.254/latest/meta-data/iam"},
        )

    extractor = WebContentExtractor(
        settings,
        transport=httpx.MockTransport(redirect_handler),
        dns_resolver=_public_dns_resolver,
    )
    with pytest.raises(WebFetchError):
        await extractor.fetch_direct_html("https://public.example.com/redirect")

    # Jina Reader returning a redirect target resolving to localhost/private must be blocked
    async def jina_bad_final_url_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": {
                    "title": "Redirected Local",
                    "url": "http://127.0.0.1:8080/internal",
                    "content": "Sensitive internal body",
                },
            },
        )

    extractor_jina_redir = WebContentExtractor(
        settings,
        transport=httpx.MockTransport(jina_bad_final_url_handler),
        dns_resolver=_public_dns_resolver,
    )
    with pytest.raises(WebFetchError):
        await extractor_jina_redir.fetch_and_extract("https://public.example.com/safe-look")

    # Invalid JINA_API_KEY (401 Unauthorized from Jina) must raise actionable JINA_AUTH_ERROR
    async def jina_invalid_key_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text='{"error": "Invalid API key"}')

    extractor_auth_err = WebContentExtractor(
        settings,
        transport=httpx.MockTransport(jina_invalid_key_handler),
        dns_resolver=_public_dns_resolver,
    )
    with pytest.raises(SearchUpstreamError) as auth_exc:
        await extractor_auth_err.fetch_and_extract("https://docs.python.org/3/")
    assert auth_exc.value.code == "JINA_AUTH_ERROR"
    assert "JINA_API_KEY" in auth_exc.value.message
    assert "jina_test_dummy_token_0001" not in auth_exc.value.message


@pytest.mark.asyncio
async def test_jina_search_headers_dedup_reliability_and_rate_limit(tmp_path: Path) -> None:
    settings = Settings(
        APP_ENV="test",
        GROQ_API_KEY="gsk_test",
        JINA_API_KEY="jina_test_dummy_token_0002",
        DATABASE_PATH=str(tmp_path / "jina_search.db"),
        UPLOAD_DIR=str(tmp_path / "uploads"),
        RESEARCH_RATE_LIMIT_RPM=2,
    )
    seen_headers: list[dict[str, str]] = []

    async def jina_search_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://s.jina.ai/"
        seen_headers.append(dict(request.headers))
        assert request.headers.get("authorization") == "Bearer jina_test_dummy_token_0002"
        assert request.headers.get("accept") == "application/json"
        body = json.loads(request.content.decode("utf-8"))
        assert body["q"]
        return httpx.Response(
            200,
            json={
                "code": 200,
                "status": 20000,
                "data": [
                    {
                        "title": "Unencrypted Blog Post on Python",
                        "url": "http://example-blog.org/python-313",
                        "description": "Unencrypted HTTP post on Python.",
                        "content": "Post content here",
                    },
                    {
                        "title": "Official Python 3.13 Release Notes",
                        "url": "https://docs.python.org/3/whatsnew/3.13.html",
                        "description": "Official CPython 3.13 highlights and JIT overview.",
                        "content": "CPython 3.13 brings experimental free-threaded mode.",
                        "publishedTime": "2025-10-01",
                    },
                    {
                        "title": "Duplicate Trailing Slash URL",
                        "url": "https://docs.python.org/3/whatsnew/3.13.html/",
                        "description": "Duplicate entry",
                        "content": "Duplicate body",
                    },
                    {
                        "title": "Unsafe Localhost Link Filtered Out",
                        "url": "http://127.0.0.1:9000/internal",
                        "description": "Should never pass citation validation",
                        "content": "Blocked",
                    },
                ],
            },
        )

    service = JinaSearchService(settings, transport=httpx.MockTransport(jina_search_handler))
    results = await service.search("Python 3.13 features")

    assert len(seen_headers) == 1
    urls = [r["url"] for r in results]
    assert "http://127.0.0.1:9000/internal" not in urls
    assert len(results) == 2
    assert results[0]["domain"] == "docs.python.org"
    assert results[0]["reliability"] == "high"
    assert results[0]["provider"] == "jina"
    assert results[1]["reliability"] == "low"

    # Second search allowed; third within 1 minute hits per-min rate limit
    await service.search("FastAPI benchmarks")
    with pytest.raises(RateLimitExceededError):
        await service.search("Third request triggers limit")

    # Unconfigured Jina raises SearchNotConfiguredError
    unconfigured_settings = Settings(APP_ENV="test", JINA_API_KEY="")
    unconfigured_settings.jina_api_key = ""
    unconfigured = JinaSearchService(unconfigured_settings)
    with pytest.raises(SearchNotConfiguredError):
        await unconfigured.search("test")


def test_live_search_chat_sse_and_citations_persistence(tmp_path: Path) -> None:
    settings = _build_stage7_settings(tmp_path)
    app = create_app(settings)

    async def jina_search_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://s.jina.ai/"
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": [
                    {
                        "title": "Official Python Docs",
                        "url": "https://docs.python.org/3/whatsnew/3.13.html",
                        "description": "Free-threaded build and experimental JIT.",
                        "content": "Detailed official CPython 3.13 notes.",
                        "publishedTime": "2026-01-15",
                    },
                    {
                        "title": "Real Python Evaluation",
                        "url": "https://realpython.com/python313-new-features/",
                        "description": "Practical guide to Python 3.13 performance.",
                        "content": "Hands-on benchmarks and benchmarks.",
                    },
                ],
            },
        )

    with TestClient(app) as client:
        authenticate_test_client(client, app)
        fake_groq = Stage7FakeGroq()
        app.state.groq = fake_groq
        app.state.orchestrator.groq = fake_groq
        app.state.research_orchestrator.groq = fake_groq
        app.state.search_service._transport = httpx.MockTransport(jina_search_handler)
        app.state.web_extractor._dns_resolver = _public_dns_resolver
        app.state.web_extractor._transport = httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {
                        "title": "Official Python Docs",
                        "url": "https://docs.python.org/3/whatsnew/3.13.html",
                        "content": "Extracted Jina Reader details about Python 3.13.",
                    },
                },
            )
        )

        res = client.post(
            "/api/chat/stream",
            json={"message": "What are the latest developments in Python 3.13?", "agent_id": "auto"},
        )
        assert res.status_code == 200
        events = _parse_sse_events(res.text)
        event_names = [name for name, _ in events]

        assert "routing" in event_names
        assert "status" in event_names
        assert "artifact" in event_names
        assert "done" in event_names

        routing = next(d for n, d in events if n == "routing")
        assert routing["agent_id"] == "research"

        artifact = next(d for n, d in events if n == "artifact")
        assert artifact["kind"] == "research_report"
        assert len(artifact["citations"]) == 2
        assert artifact["citations"][0]["url"] == "https://docs.python.org/3/whatsnew/3.13.html"

        done = next(d for n, d in events if n == "done")
        saved_citations = done["message"]["metadata"]["citations"]
        assert len(saved_citations) == 2

        # Verify persisted in research history endpoint
        hist = client.get("/api/research/history").json()
        assert len(hist) == 1
        assert len(hist[0]["sources"]) == 2


def test_deep_research_jina_reader_comparison_and_history_memory(tmp_path: Path) -> None:
    settings = _build_stage7_settings(tmp_path)
    app = create_app(settings)
    seen_queries: list[str] = []

    async def jina_search_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://s.jina.ai/"
        body = json.loads(request.content.decode("utf-8"))
        seen_queries.append(body["q"])
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": [
                    {
                        "title": "Official Framework Guide",
                        "url": f"https://fastapi.tiangolo.com/{len(seen_queries)}",
                        "description": f"High performance findings for {body['q']}.",
                        "content": f"Full content retrieved via Jina Search for {body['q']}.",
                    },
                    {
                        "title": "ArXiv Systems Paper",
                        "url": f"https://arxiv.org/abs/2601.000{len(seen_queries)}",
                        "description": f"Empirical benchmarks on {body['q']}.",
                        "content": f"Benchmark observations on {body['q']}.",
                    },
                ],
            },
        )

    async def jina_reader_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://r.jina.ai/"
        assert request.headers.get("authorization") == "Bearer jina_test_dummy_token_0001"
        body = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": {
                    "title": "AURA Safe Web Reader Guide",
                    "description": "Clean article extracted by Jina Reader.",
                    "url": body["url"],
                    "publishedTime": "2026-03-10",
                    "content": "AURA Safe Extraction validates public URLs before invoking Jina Reader and strips clutter cleanly.",
                },
            },
        )

    # Also keep direct HTML cleaner unit-verified
    sample_html = """
    <html><head><title>Direct Cleaner</title></head>
    <body><nav>Nav</nav><article><p>Clean article text.</p></article><script>alert(1)</script></body></html>
    """
    parsed = parse_html_article(sample_html, url="https://docs.python.org/guide")
    assert parsed["content"] == "Clean article text."

    with TestClient(app) as client:
        authenticate_test_client(client, app)
        fake_groq = Stage7FakeGroq()
        app.state.groq = fake_groq
        app.state.search_service._transport = httpx.MockTransport(jina_search_handler)
        app.state.web_extractor._transport = httpx.MockTransport(jina_reader_handler)
        app.state.web_extractor._dns_resolver = _public_dns_resolver

        # 1. Deep Research SSE (/api/research/run)
        deep_res = client.post(
            "/api/research/run",
            json={"query": "Open-weight AI models 2026", "mode": "deep"},
        )
        assert deep_res.status_code == 200
        events = _parse_sse_events(deep_res.text)
        statuses = [d.get("stage") for n, d in events if n == "status"]
        assert "planning" in statuses
        assert "searching" in statuses
        assert "analyzing" in statuses

        done_deep = next(d for n, d in events if n == "done")
        assert done_deep["mode"] == "deep"
        assert len(done_deep["sub_questions"]) == 3
        assert len(seen_queries) == 3
        md = done_deep["full_text"]
        for heading in (
            "## 1. Executive Summary",
            "## 2. Introduction",
            "## 3. Key Findings",
            "## 4. Detailed Analysis",
            "## 5. Comparisons",
            "## 6. Limitations",
            "## 7. Conclusion",
            "## 8. References",
        ):
            assert heading in md

        # 2. Website URL Summarizer endpoint using Jina Reader
        url_res = client.post(
            "/api/research/summarize-url",
            json={
                "url": "https://docs.python.org/safe-reader",
                "question": "How does extraction work?",
            },
        )
        assert url_res.status_code == 200
        url_data = url_res.json()
        assert url_data["title"] == "AURA Safe Web Reader Guide"
        assert "### Overview" in url_data["markdown"]
        assert len(url_data["citations"]) == 1

        # 3. Comparison Engine run
        cmp_res = client.post(
            "/api/research/run",
            json={"query": "Compare FastAPI vs Django for APIs", "mode": "comparison"},
        )
        assert cmp_res.status_code == 200
        cmp_done = next(d for n, d in _parse_sse_events(cmp_res.text) if n == "done")
        assert "| Framework |" in cmp_done["full_text"]

        # 4. History search, bookmark (Save Research), Save to Memory, and Delete
        all_hist = client.get("/api/research/history").json()
        assert len(all_hist) == 3

        search_hist = client.get("/api/research/history?search=Django").json()
        assert len(search_hist) == 1

        deep_id = done_deep["report"]["id"]
        patched = client.patch(
            f"/api/research/history/{deep_id}",
            json={"is_saved": True, "title": "Pinned Deep Research Report"},
        )
        assert patched.status_code == 200
        assert patched.json()["is_saved"] is True

        saved_only = client.get("/api/research/history?saved_only=true").json()
        assert len(saved_only) == 1
        assert saved_only[0]["title"] == "Pinned Deep Research Report"

        mem_res = client.post(
            f"/api/research/history/{deep_id}/save-memory",
            json={"category": "Projects", "importance": 4},
        )
        assert mem_res.status_code == 201
        assert "Pinned Deep Research Report" in mem_res.json()["content"]

        bad_mem = client.post(
            f"/api/research/history/{deep_id}/save-memory",
            json={"note": "api_key=jina_secretkeyvalue12345"},
        )
        assert bad_mem.status_code == 400
        assert "SENSITIVE_MEMORY_REJECTED" in bad_mem.text

        del_res = client.delete(f"/api/research/history/{deep_id}")
        assert del_res.status_code == 204
        assert len(client.get("/api/research/history?saved_only=true").json()) == 0
