"""Stage 9 tests for Unified Multi-Model AI Intelligence, AURA AUTO router, collaboration, and controlled fallback."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import GroqRateLimitError, SarvamUpstreamError
from app.main import create_app
from app.services.groq_client import GroqClientService, StreamToken
from app.services.provider_router import (
    AUTO_MODE_ID,
    MultiProviderLLMService,
    analyze_prompt_language,
)
from app.services.sarvam_client import SarvamClientService
from conftest import authenticate_test_client


def _parse_sse(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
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


class _UnifiedFakeGroq(GroqClientService):
    def __init__(self, settings: Settings, *, fail_stream: bool = False) -> None:
        super().__init__(settings)
        self._fail_stream = fail_stream
        self.calls: list[dict[str, Any]] = []

    @property
    def is_configured(self) -> bool:
        return True

    async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        return [
            {
                "id": "openai/gpt-oss-120b",
                "label": "GPT-OSS 120B",
                "owned_by": "OpenAI",
                "provider": "groq",
                "tier": "reasoning",
                "available": True,
                "configured": True,
                "context_window": 131072,
                "capabilities": ["reasoning", "coding", "research", "general"],
            },
            {
                "id": "openai/gpt-oss-20b",
                "label": "GPT-OSS 20B",
                "owned_by": "OpenAI",
                "provider": "groq",
                "tier": "fast",
                "available": True,
                "configured": True,
                "context_window": 131072,
                "capabilities": ["fast", "general", "voice"],
            },
            {
                "id": "qwen/qwen3.8-27b",
                "label": "Qwen 3.8 27B",
                "owned_by": "Alibaba Cloud",
                "provider": "groq",
                "tier": "reasoning",
                "available": True,
                "configured": True,
                "context_window": 131072,
                "capabilities": ["reasoning", "coding", "multilingual"],
            },
            {
                "id": "allam-2-7b",
                "label": "ALLaM 2 7B",
                "owned_by": "SDAIA",
                "provider": "groq",
                "tier": "fast",
                "available": True,
                "configured": True,
                "context_window": 4096,
                "capabilities": ["fast", "general", "arabic"],
            },
        ]

    async def complete_json(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 400,
    ) -> str:
        text = messages[-1]["content"].lower()
        if "extract concrete tasks" in (messages[0]["content"] or "").lower():
            return '{"items": []}'
        if "python" in text or "code" in text or "api" in text:
            return '{"agent_id": "coding", "collaborate_with": null, "reason": "Coding request"}'
        return '{"agent_id": "conversational", "collaborate_with": null, "reason": "General dialogue"}'

    async def complete_text(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 450,
    ) -> str:
        self.calls.append({"kind": "complete_text", "model": model, "messages": messages})
        return f"Groq ({model}) structured technical analysis."

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.6,
        max_tokens: int = 1200,
    ) -> AsyncIterator[StreamToken]:
        self.calls.append({"kind": "stream_chat", "model": model, "messages": messages})
        if self._fail_stream:
            raise GroqRateLimitError("Simulated Groq 429 rate limit")
        yield StreamToken(delta=f"Groq[{model}]: Unified answer complete.")
        yield StreamToken(delta="", prompt_tokens=30, completion_tokens=8, is_final=True)


class _UnifiedFakeSarvam(SarvamClientService):
    def __init__(self, settings: Settings, *, fail_stream: bool = False) -> None:
        super().__init__(settings)
        self._fail_stream = fail_stream
        self.calls: list[dict[str, Any]] = []

    async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        return [
            {
                "id": "sarvam-105b",
                "label": "Sarvam 105B",
                "owned_by": "Sarvam AI",
                "provider": "sarvam",
                "tier": "reasoning",
                "available": True,
                "configured": True,
                "capabilities": ["reasoning", "indic", "multilingual", "coding"],
            },
            {
                "id": "sarvam-105b-conversations",
                "label": "Sarvam 105B Conversations",
                "owned_by": "Sarvam AI",
                "provider": "sarvam",
                "tier": "fast",
                "available": True,
                "configured": True,
                "capabilities": ["indic", "multilingual", "fast", "voice"],
            },
        ]

    async def complete_text(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.25,
        max_tokens: int = 900,
    ) -> str:
        self.calls.append({"kind": "complete_text", "model": model, "messages": messages})
        return f"Sarvam ({model}) Indic interpretation and nuance brief."

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.5,
        max_tokens: int = 1600,
    ) -> AsyncIterator[StreamToken]:
        self.calls.append({"kind": "stream_chat", "model": model, "messages": messages})
        if self._fail_stream:
            raise SarvamUpstreamError("Simulated Sarvam 503 failure", status_code=503)
        sys_txt = messages[0]["content"]
        has_bridge = "Collaborating Provider Brief" in sys_txt
        tag = "collab+" if has_bridge else ""
        yield StreamToken(delta=f"Sarvam[{tag}{model}]: Unified multilingual answer.")
        yield StreamToken(delta="", prompt_tokens=28, completion_tokens=9, is_final=True)


def test_groq_tier_regex_and_sarvam_live_discovery() -> None:
    """Fix check: gpt-oss-120b & qwen3.8-27b must classify as 'reasoning' (never 'fast' substring bug)."""
    from app.services.groq_client import _FAST_SIZE_RE

    assert _FAST_SIZE_RE.search("openai/gpt-oss-120b") is None
    assert _FAST_SIZE_RE.search("qwen/qwen3.8-27b") is None
    assert _FAST_SIZE_RE.search("openai/gpt-oss-20b") is not None
    assert _FAST_SIZE_RE.search("allam-2-7b") is not None

    lang_gu, is_indic_gu, script_gu = analyze_prompt_language("કેમ છો AURA AI?")
    assert lang_gu == "gu-IN" and is_indic_gu is True and script_gu is True

    lang_hi, is_indic_hi, script_hi = analyze_prompt_language("पायथन कोड लिखें")
    assert lang_hi == "hi-IN" and is_indic_hi is True and script_hi is True

    lang_en, is_indic_en, _ = analyze_prompt_language("Explain dependency injection in FastAPI")
    assert lang_en == "en-IN" and is_indic_en is False


@pytest.mark.asyncio
async def test_sarvam_live_v1_models_discovery_and_auth_gating() -> None:
    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {"id": "sarvam-105b", "object": "model", "owned_by": "sarvam"},
                        {"id": "sarvam-105b-conversations", "object": "model", "owned_by": "sarvam"},
                    ],
                },
            )
        return httpx.Response(404)

    svc = SarvamClientService(
        Settings(SARVAM_API_KEY="sarvam-valid-key"),
        transport=httpx.MockTransport(ok_handler),
    )
    models = await svc.list_models(force_refresh=True)
    assert [m["id"] for m in models] == ["sarvam-105b", "sarvam-105b-conversations"]
    assert all(m["available"] is True and m["provider"] == "sarvam" for m in models)

    def bad_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Invalid key"}})

    bad_svc = SarvamClientService(
        Settings(SARVAM_API_KEY="sarvam-invalid-key"),
        transport=httpx.MockTransport(bad_handler),
    )
    bad_models = await bad_svc.list_models(force_refresh=True)
    assert bad_models == []
    assert bad_svc.last_live_error is not None


@pytest.mark.asyncio
async def test_aura_auto_planning_matrix_and_manual_respect() -> None:
    settings = Settings(GROQ_API_KEY="gsk-test", SARVAM_API_KEY="sk-sarvam-test")
    groq = _UnifiedFakeGroq(settings)
    sarvam = _UnifiedFakeSarvam(settings)
    router = MultiProviderLLMService(settings=settings, groq=groq, sarvam=sarvam)

    # 1. Fast simple English Q&A -> Speed-managed fast tier model
    p_fast = await router.plan_execution(
        user_message="What is the boiling point of water?",
        requested_model=AUTO_MODE_ID,
    )
    assert p_fast.mode == "auto" and p_fast.strategy == "groq_only"
    assert p_fast.primary_model in ("openai/gpt-oss-20b", "allam-2-7b", "qwen/qwen3.8-27b")

    # 2. Coding/Reasoning -> gpt-oss-120b
    p_code = await router.plan_execution(
        user_message="Design a distributed Python FastAPI rate limiter using token buckets.",
        agent_id="coding",
        requested_model=AUTO_MODE_ID,
    )
    assert p_code.strategy == "groq_only" and p_code.primary_model == "openai/gpt-oss-120b"

    # 3. Gujarati / Hindi conversational -> Sarvam native
    p_gu = await router.plan_execution(
        user_message="ગુજરાતના મુખ્ય ઐતિહાસિક સ્થળો કયા છે?",
        requested_model=AUTO_MODE_ID,
    )
    assert p_gu.strategy == "sarvam_only" and p_gu.primary_provider == "sarvam"
    assert p_gu.detected_language == "gu-IN"

    # 4. Technical/code explained in Hindi -> Strategy C (groq_then_sarvam)
    p_c = await router.plan_execution(
        user_message="Explain Python async/await and event loop architecture step by step in Hindi.",
        agent_id="coding",
        requested_model=AUTO_MODE_ID,
    )
    assert p_c.strategy == "groq_then_sarvam"
    assert p_c.secondary_provider == "groq" and p_c.primary_provider == "sarvam"

    # 5. Indic script coding request -> Strategy D (sarvam_then_groq)
    p_d = await router.plan_execution(
        user_message="Pythonમાં FastAPI API બનાવવાનો code લખો.",
        agent_id="coding",
        requested_model=AUTO_MODE_ID,
    )
    assert p_d.strategy == "sarvam_then_groq"
    assert p_d.secondary_provider == "sarvam" and p_d.primary_provider == "groq"

    # 6. Parallel strategy E
    p_e = await router.plan_execution(
        user_message="Please cross-check and collaborate with both models on SQLite vs PostgreSQL architecture.",
        requested_model=AUTO_MODE_ID,
    )
    assert p_e.strategy == "parallel"
    assert p_e.primary_provider == "groq" and p_e.secondary_provider == "sarvam"

    # 7. Manual selection NEVER switches providers
    p_manual = await router.plan_execution(
        user_message="ગુજરાતીમાં ઉત્તર આપો",
        requested_provider="groq",
        requested_model="openai/gpt-oss-20b",
    )
    assert p_manual.mode == "manual"
    assert p_manual.primary_provider == "groq"
    assert p_manual.primary_model == "openai/gpt-oss-20b"
    assert router.get_auto_fallback(p_manual, "groq") is None


def test_unified_orchestration_e2e_collaboration_and_controlled_fallback(tmp_path: Path) -> None:
    settings = Settings(
        GROQ_API_KEY="gsk-stage9",
        SARVAM_API_KEY="sk-stage9",
        DATABASE_PATH=str(tmp_path / "stage9.db"),
        UPLOAD_DIR=str(tmp_path / "stage9_uploads"),
    )
    settings.groq_api_key = "gsk-stage9"
    settings.sarvam_api_key = "sk-stage9"

    app = create_app(settings=settings)
    with TestClient(app) as client:
        authenticate_test_client(client, app)
        fake_groq = _UnifiedFakeGroq(settings)
        fake_sarvam = _UnifiedFakeSarvam(settings)
        app.state.groq = fake_groq
        app.state.sarvam = fake_sarvam
        app.state.orchestrator.groq = fake_groq
        app.state.orchestrator.sarvam = fake_sarvam
        app.state.provider_router.sync_clients(groq=fake_groq, sarvam=fake_sarvam)

        # Unified catalog /api/models returns both providers' verified models
        models = client.get("/api/models").json()
        ids = {m["id"] for m in models}
        assert {"openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b", "allam-2-7b", "sarvam-105b", "sarvam-105b-conversations"} <= ids

        prov = client.get("/api/providers").json()
        assert prov["default_provider"] == "auto"
        assert prov["default_model"] == "aura-auto"

        # 1. AURA AUTO Gujarati turns route to Sarvam AI cleanly and store aura-auto
        gu_res = client.post(
            "/api/chat/stream",
            json={"message": "તમે કેમ છો ઓરા?", "provider": "auto", "model": "aura-auto", "agent_id": "conversational"},
        )
        assert gu_res.status_code == 200
        gu_events = _parse_sse(gu_res.text)
        gu_routing = next(d for e, d in gu_events if e == "routing")
        gu_done = next(d for e, d in gu_events if e == "done")
        assert gu_routing["provider"] == "sarvam"
        assert gu_routing["model_mode"] == "auto"
        assert "Sarvam[" in gu_done["message"]["content"]

        # 2. AURA AUTO Strategy C collaboration (Groq reasoning + Sarvam Hindi delivery)
        collab_res = client.post(
            "/api/chat/stream",
            json={
                "message": "Write Python microservice error handling architecture and explain in Hindi.",
                "provider": "auto",
                "model": "aura-auto",
                "agent_id": "coding",
            },
        )
        assert collab_res.status_code == 200
        collab_events = _parse_sse(collab_res.text)
        collab_done = next(d for e, d in collab_events if e == "done")
        meta = collab_done["message"]["metadata"]
        assert meta["execution_strategy"] == "groq_then_sarvam"
        assert {m["provider"] for m in meta["models_used"]} == {"groq", "sarvam"}
        assert "collab+" in collab_done["message"]["content"]

        # 3. Parallel collaboration strategy (E)
        par_res = client.post(
            "/api/chat",
            json={
                "message": "Cross-check with both models whether Redis or SQLite is better for sessions.",
                "provider": "auto",
                "model": "aura-auto",
                "agent_id": "conversational",
            },
        )
        assert par_res.status_code == 200
        par_body = par_res.json()
        assert par_body["routing"]["execution_strategy"] == "parallel"
        assert {m["provider"] for m in par_body["message"]["metadata"]["models_used"]} == {"groq", "sarvam"}

        # 4. Controlled Fallback in AURA AUTO when Groq throws rate limit
        failing_groq = _UnifiedFakeGroq(settings, fail_stream=True)
        app.state.groq = failing_groq
        app.state.orchestrator.groq = failing_groq
        app.state.provider_router.sync_clients(groq=failing_groq)

        fb_res = client.post(
            "/api/chat/stream",
            json={"message": "What is TLS encryption?", "provider": "auto", "model": "aura-auto", "agent_id": "conversational"},
        )
        assert fb_res.status_code == 200
        fb_events = _parse_sse(fb_res.text)
        fb_done = next(d for e, d in fb_events if e == "done")
        assert fb_done["message"]["metadata"]["provider"] == "sarvam"
        assert fb_done["message"]["metadata"]["fallback_used"] is True

        # 5. Manual model selection NEVER silently falls back to alternate provider
        manual_err_res = client.post(
            "/api/chat/stream",
            json={"message": "What is TLS?", "provider": "groq", "model": "openai/gpt-oss-120b", "agent_id": "conversational"},
        )
        assert manual_err_res.status_code == 200
        manual_events = _parse_sse(manual_err_res.text)
        err = next(d for e, d in manual_events if e == "error")
        assert err["code"] == "GROQ_RATE_LIMIT"
