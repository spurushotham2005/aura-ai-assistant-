"""Stage 18 tests: Dynamic Speed-Based AI Model Selection (AURA AUTO, HIGH, MEDIUM, LOW)."""

from __future__ import annotations

import io
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings
from app.main import create_app
from app.services.groq_client import GroqClientService, StreamToken
from app.services.pollinations_client import PollinationsClientService
from app.services.provider_manager import (
    SPEED_MODE_AUTO,
    SPEED_MODE_HIGH,
    SPEED_MODE_LOW,
    SPEED_MODE_MEDIUM,
    AIProviderManager,
    derive_model_speed_tiers,
    score_model_for_mode,
)
from app.services.provider_router import MultiProviderLLMService
from app.services.sarvam_client import SarvamClientService
from conftest import authenticate_test_client

TEST_GROQ_KEY = "gsk_stage18_groq_secret_12345"
TEST_SARVAM_KEY = "sk_stage18_sarvam_secret_67890"
TEST_POLL_KEY = "sk_stage18_poll_secret_abcdef"


def _isolated_settings(tmp_path: Path, **overrides: Any) -> Settings:
    cfg: dict[str, Any] = {
        "GROQ_API_KEY": "",
        "SARVAM_API_KEY": "",
        "POLLINATIONS_API_KEY": "",
        "JINA_API_KEY": "",
        "TAVILY_API_KEY": "",
        "AUTH_SECRET_KEY": "stage18-speed-selection-test-secret-key-32-bytes",
        "DATABASE_PATH": str(tmp_path / "stage18.db"),
        "UPLOAD_DIR": str(tmp_path / "uploads"),
        "GENERATED_IMAGES_DIR": str(tmp_path / "generated_images"),
    }
    cfg.update(overrides)
    s = Settings(**cfg)
    for k in ("groq_api_key", "sarvam_api_key", "pollinations_api_key", "jina_api_key", "tavily_api_key"):
        if not overrides.get(k.upper()):
            setattr(s, k, "")
    return s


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


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (48, 48), color=(30, 120, 230)).save(buf, format="PNG")
    return buf.getvalue()


def test_dynamic_categorization_never_uses_names_or_sizes_alone(tmp_path: Path) -> None:
    s = _isolated_settings(tmp_path, GROQ_API_KEY=TEST_GROQ_KEY)
    mgr = AIProviderManager(settings=s, groq=GroqClientService(s), sarvam=SarvamClientService(s))

    # Misleading names: "tiny-7b" is slow at 1500ms, while "behemoth-405b" is ultra-fast at 135ms
    slow_small = {
        "id": "custom/tiny-7b-slow",
        "label": "Tiny 7B Slow",
        "provider": "groq",
        "tier": "fast",
        "capabilities": ["fast", "general"],
        "context_window": 8192,
        "available": True,
        "configured": True,
    }
    fast_big = {
        "id": "custom/behemoth-405b-turbo",
        "label": "Behemoth 405B Turbo",
        "provider": "groq",
        "tier": "reasoning",
        "capabilities": ["reasoning", "coding", "fast", "general"],
        "context_window": 131072,
        "available": True,
        "configured": True,
    }

    mgr.health.record_model_success("custom/tiny-7b-slow", latency_ms=1550.0, ttft_ms=1380.0, provider="groq")
    mgr.health.record_model_success("custom/behemoth-405b-turbo", latency_ms=145.0, ttft_ms=135.0, provider="groq")

    fast_big_metrics = mgr.health.get_model_metrics("custom/behemoth-405b-turbo")
    slow_small_metrics = mgr.health.get_model_metrics("custom/tiny-7b-slow")
    assert "low" in derive_model_speed_tiers(fast_big, fast_big_metrics)
    assert "high" in derive_model_speed_tiers(fast_big, fast_big_metrics)
    assert "low" not in derive_model_speed_tiers(slow_small, slow_small_metrics)

    best_low, _ = mgr.select_best_model([slow_small, fast_big], speed_mode=SPEED_MODE_LOW, task_type="fast_qa")
    assert best_low is not None and best_low["id"] == "custom/behemoth-405b-turbo"

    # Flip live telemetry: now tiny-7b speeds up cleanly while behemoth degrades -> dynamic switch!
    for _ in range(8):
        mgr.health.record_model_success("custom/tiny-7b-slow", latency_ms=130.0, ttft_ms=115.0, provider="groq")
        mgr.health.record_model_success("custom/behemoth-405b-turbo", latency_ms=1900.0, ttft_ms=1750.0, provider="groq")

    best_low_after, _ = mgr.select_best_model([slow_small, fast_big], speed_mode=SPEED_MODE_LOW, task_type="fast_qa")
    assert best_low_after is not None and best_low_after["id"] == "custom/tiny-7b-slow"

    # HIGH still honors intelligence + reasoning capability even if slower
    s_high = score_model_for_mode(fast_big, mgr.health.get_model_metrics("custom/behemoth-405b-turbo"), speed_mode=SPEED_MODE_HIGH, task_type="coding")
    s_low_cap = score_model_for_mode(slow_small, mgr.health.get_model_metrics("custom/tiny-7b-slow"), speed_mode=SPEED_MODE_HIGH, task_type="coding")
    assert s_high > s_low_cap


@pytest.mark.asyncio
async def test_all_four_speed_modes_and_capability_fallback(tmp_path: Path) -> None:
    s = _isolated_settings(tmp_path, GROQ_API_KEY=TEST_GROQ_KEY, SARVAM_API_KEY=TEST_SARVAM_KEY, POLLINATIONS_API_KEY=TEST_POLL_KEY)

    class _MockGroq(GroqClientService):
        is_configured = True
        last_live_error = None

        async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
            return [
                {"id": "openai/gpt-oss-120b", "provider": "groq", "tier": "reasoning", "available": True},
                {"id": "qwen/qwen3.8-27b", "provider": "groq", "tier": "reasoning", "available": True},
                {"id": "openai/gpt-oss-20b", "provider": "groq", "tier": "fast", "available": True},
                {"id": "allam-2-7b", "provider": "groq", "tier": "fast", "available": True},
            ]

    class _MockSarvam(SarvamClientService):
        is_configured = True
        last_live_error = None

        async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
            return [
                {"id": "sarvam-105b", "provider": "sarvam", "tier": "reasoning", "available": True},
                {"id": "sarvam-105b-conversations", "provider": "sarvam", "tier": "fast", "available": True},
            ]

    class _MockPoll(PollinationsClientService):
        is_configured = True
        last_live_error = None

        async def list_text_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
            return [
                {
                    "id": "openai/gpt-5.4-nano",
                    "provider": "pollinations",
                    "tier": "fast",
                    "input_modalities": ["text", "image"],
                    "capabilities": ["fast", "general", "vision", "ocr"],
                    "available": True,
                },
                {
                    "id": "openai/gpt-6.2-sol",
                    "provider": "pollinations",
                    "tier": "reasoning",
                    "input_modalities": ["text", "image"],
                    "capabilities": ["reasoning", "coding", "vision"],
                    "available": True,
                },
            ]

    router = MultiProviderLLMService(
        settings=s,
        groq=_MockGroq(s),
        sarvam=_MockSarvam(s),
        pollinations=_MockPoll(s),
    )

    # 1. AURA AUTO picks different models based on task complexity
    auto_greeting = await router.plan_execution(requested_model=SPEED_MODE_AUTO, user_message="Hi!")
    auto_coding = await router.plan_execution(requested_model=SPEED_MODE_AUTO, user_message="Architect a distributed FastAPI microservice queue in Python.")
    auto_math = await router.plan_execution(requested_model=SPEED_MODE_AUTO, user_message="Solve the quadratic equation x^2 - 7x + 12 = 0 and prove it.")
    auto_indic = await router.plan_execution(requested_model=SPEED_MODE_AUTO, user_message="નમસ્તે, આજનું હવામાન કેવું છે?")

    assert auto_greeting.speed_mode == SPEED_MODE_AUTO
    assert auto_greeting.primary_model in ("openai/gpt-oss-20b", "allam-2-7b")
    assert auto_coding.primary_model == "openai/gpt-oss-120b"
    assert auto_math.primary_model == "qwen/qwen3.8-27b"
    assert auto_indic.primary_provider == "sarvam"

    # 2. HIGH maximizes intelligence even on short chat
    high_plan = await router.plan_execution(requested_speed_mode=SPEED_MODE_HIGH, user_message="Hello there")
    assert high_plan.speed_mode == SPEED_MODE_HIGH
    assert high_plan.primary_model == "openai/gpt-oss-120b"

    # 3. MEDIUM balances speed & capability
    med_plan = await router.plan_execution(requested_speed_mode=SPEED_MODE_MEDIUM, user_message="Explain how DNS caching works.")
    assert med_plan.speed_mode == SPEED_MODE_MEDIUM
    assert med_plan.primary_model == "qwen/qwen3.8-27b"

    # 4. LOW maximizes speed while preserving capability (never sends coding to 4k non-coding model)
    low_chat = await router.plan_execution(requested_speed_mode=SPEED_MODE_LOW, user_message="Say hi")
    low_code = await router.plan_execution(requested_speed_mode=SPEED_MODE_LOW, user_message="Write a quick Python bubble sort function")
    low_indic = await router.plan_execution(requested_speed_mode=SPEED_MODE_LOW, user_message="નમસ્તે મિત્ર")
    assert low_chat.speed_mode == SPEED_MODE_LOW
    assert low_chat.primary_model in ("openai/gpt-oss-20b", "allam-2-7b", "qwen/qwen3.8-27b")
    assert low_code.primary_model in ("qwen/qwen3.8-27b", "openai/gpt-oss-20b")
    assert low_code.primary_model != "allam-2-7b"
    assert low_indic.primary_model == "sarvam-105b-conversations"

    # 5. Fallback switching across HIGH, MEDIUM, LOW when Groq fails
    catalog = await router.list_all_models()
    fb_high = router.get_auto_fallback(high_plan, "groq", catalog=catalog)
    fb_low = router.get_auto_fallback(low_chat, "groq", catalog=catalog)
    assert fb_high is not None and fb_high[0] == "sarvam"
    assert fb_low is not None and fb_low[0] == "sarvam"


@pytest.mark.asyncio
async def test_pollinations_list_delta_parsing_and_community_filter(tmp_path: Path) -> None:
    s = _isolated_settings(tmp_path, POLLINATIONS_API_KEY=TEST_POLL_KEY)

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/text/models":
            return httpx.Response(
                200,
                json=[
                    {"name": "community/random-clone", "output_modalities": ["text"]},
                    {"name": "mistralai/mistral-large-4", "input_modalities": ["text", "image"], "output_modalities": ["text"]},
                ],
            )
        if req.url.path == "/v1/chat/completions":
            sse_body = (
                'data: {"choices":[{"delta":{"content":[{"type":"text","text":"Hello "},{"type":"text","text":"world!"}]}}]}\n\n'
                'data: {"choices":[{"delta":{"content":" Done."}}],"usage":{"prompt_tokens":10,"completion_tokens":4}}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse_body, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    poll = PollinationsClientService(s, transport=httpx.MockTransport(handler))
    models = await poll.list_text_models(force_refresh=True)
    ids = [m["id"] for m in models]
    assert "community/random-clone" not in ids
    assert "mistralai/mistral-large-4" in ids

    text = await poll.complete_text(messages=[{"role": "user", "content": "hi"}], model="mistralai/mistral-large-4")
    assert text == "Hello world! Done."


def test_speed_api_providers_persistence_and_vision_routing(tmp_path: Path) -> None:
    s = _isolated_settings(
        tmp_path,
        GROQ_API_KEY=TEST_GROQ_KEY,
        SARVAM_API_KEY=TEST_SARVAM_KEY,
        POLLINATIONS_API_KEY=TEST_POLL_KEY,
    )
    app = create_app(settings=s)

    seen_models: list[str] = []

    class _FakeStreamingGroq(GroqClientService):
        async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
            return [
                {"id": "openai/gpt-oss-120b", "provider": "groq", "tier": "reasoning", "available": True},
                {"id": "qwen/qwen3.8-27b", "provider": "groq", "tier": "reasoning", "available": True},
                {"id": "openai/gpt-oss-20b", "provider": "groq", "tier": "fast", "available": True},
            ]

        async def complete_json(self, **_kwargs: Any) -> str:
            return '{"agent_id": "conversational", "collaborate_with": null, "reason": "Unified dialogue"}'

        async def complete_text(self, **_kwargs: Any) -> str:
            return "Summary."

        async def stream_chat(
            self,
            *,
            messages: list[dict[str, str]],
            model: str | None = None,
            temperature: float = 0.25,
            max_tokens: int = 1600,
        ) -> AsyncIterator[StreamToken]:
            chosen = model or self.settings.default_groq_model
            seen_models.append(chosen)
            yield StreamToken(delta=f"Answer via {chosen}.")
            yield StreamToken(delta="", prompt_tokens=15, completion_tokens=6, is_final=True)

    class _FakeSarvam(SarvamClientService):
        async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
            return [
                {"id": "sarvam-105b", "provider": "sarvam", "tier": "reasoning", "available": True},
                {"id": "sarvam-105b-conversations", "provider": "sarvam", "tier": "fast", "available": True},
            ]

    def poll_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/text/models":
            return httpx.Response(
                200,
                json=[
                    {"name": "openai/gpt-5.4-nano", "input_modalities": ["text", "image"], "output_modalities": ["text"]},
                    {"name": "openai/gpt-6.2-sol", "input_modalities": ["text", "image"], "output_modalities": ["text"]},
                ],
            )
        if req.url.path == "/image/models":
            return httpx.Response(200, json=[{"name": "black-forest-labs/flux.1-schnell", "output_modalities": ["image"]}])
        if req.url.path == "/v1/chat/completions":
            body = json.loads(req.content.decode("utf-8"))
            v_model = body["model"]
            seen_models.append(f"vision:{v_model}")
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": f"Vision via {v_model}"}}],
                    "usage": {"prompt_tokens": 22, "completion_tokens": 9},
                },
            )
        return httpx.Response(404)

    with TestClient(app) as client:
        authenticate_test_client(client, app)
        app.state.pollinations._transport = httpx.MockTransport(poll_handler)
        fake_groq = _FakeStreamingGroq(s)
        fake_sarvam = _FakeSarvam(s)
        app.state.groq = fake_groq
        app.state.sarvam = fake_sarvam
        app.state.orchestrator.groq = fake_groq
        app.state.orchestrator.sarvam = fake_sarvam
        app.state.provider_manager.sync_clients(groq=fake_groq, sarvam=fake_sarvam)
        app.state.provider_router.sync_clients(groq=fake_groq, sarvam=fake_sarvam)

        # 1. /api/providers exposes all 4 speed modes cleanly without hardcoded unavailable fakes
        prov = client.get("/api/providers").json()
        assert prov["default_speed_mode"] == "aura-auto"
        assert [m["id"] for m in prov["speed_modes"]] == ["aura-auto", "high", "medium", "low"]
        for sm in prov["speed_modes"]:
            assert sm["recommended_model"] is not None

        # 2. HIGH speed mode persisted cleanly on conversation & respected on follow-up turn
        r_high = client.post("/api/chat/stream", json={"message": "Hello there", "speed_mode": "high"})
        assert r_high.status_code == 200
        evs_high = _parse_sse(r_high.text)
        done_high = next(d for ev, d in evs_high if ev == "done")
        assert done_high["routing"]["speed_mode"] == "high"
        assert done_high["routing"]["model"] == "openai/gpt-oss-120b"
        conv_id = done_high["conversation_id"]

        # Follow-up in same conversation without explicit speed_mode preserves 'high'
        r_follow = client.post("/api/chat/stream", json={"conversation_id": conv_id, "message": "Thanks!"})
        done_follow = next(d for ev, d in _parse_sse(r_follow.text) if ev == "done")
        assert done_follow["routing"]["speed_mode"] == "high"
        assert done_follow["routing"]["model"] == "openai/gpt-oss-120b"

        # 3. Switching to LOW selects fast model cleanly
        r_low = client.post("/api/chat/stream", json={"conversation_id": conv_id, "message": "Say hi", "speed_mode": "low"})
        done_low = next(d for ev, d in _parse_sse(r_low.text) if ev == "done")
        assert done_low["routing"]["speed_mode"] == "low"
        assert done_low["routing"]["model"] == "openai/gpt-oss-20b"

        # 4. Uploaded image vision routing respects HIGH vs LOW without breaking vision capabilities
        up = client.post("/api/documents/upload", files={"file": ("snap.png", _make_png_bytes(), "image/png")})
        doc_id = up.json()["id"]
        r_vis_high = client.post(
            "/api/chat/stream",
            json={"message": "Describe this image in detail", "document_ids": [doc_id], "speed_mode": "high"},
        )
        done_vis = next(d for ev, d in _parse_sse(r_vis_high.text) if ev == "done")
        assert done_vis["routing"]["provider"] == "pollinations"
        assert done_vis["routing"]["model"] == "openai/gpt-6.2-sol"
