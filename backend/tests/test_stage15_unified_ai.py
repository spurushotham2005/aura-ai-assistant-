"""Stage 15 tests: DeepSeek complete removal, Unified AI routing, Image generation progress, Editing & Vision."""

from __future__ import annotations

import base64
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
from app.core.exceptions import UnsupportedProviderError
from app.main import create_app
from app.services.groq_client import GroqClientService, StreamToken
from app.services.pollinations_client import PollinationsClientService
from app.services.provider_router import AUTO_MODE_ID, MultiProviderLLMService
from app.services.request_classifier import classify_request
from app.services.sarvam_client import SarvamClientService
from conftest import authenticate_test_client

TEST_POLL_KEY = "sk_stage15_pollinations_secret_123456"
TEST_GROQ_KEY = "gsk_stage15_groq_secret_789012"
TEST_SARVAM_KEY = "sk_stage15_sarvam_secret_345678"


def _make_png_bytes(color: tuple[int, int, int] = (20, 140, 240), size: tuple[int, int] = (64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="PNG")
    return buf.getvalue()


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


def _isolated_settings(tmp_path: Path, **overrides: Any) -> Settings:
    cfg: dict[str, Any] = {
        "GROQ_API_KEY": "",
        "SARVAM_API_KEY": "",
        "POLLINATIONS_API_KEY": "",
        "JINA_API_KEY": "",
        "TAVILY_API_KEY": "",
        "AUTH_SECRET_KEY": "stage15-unified-ai-test-secret-key-32-bytes",
        "DATABASE_PATH": str(tmp_path / "stage15.db"),
        "UPLOAD_DIR": str(tmp_path / "uploads"),
        "GENERATED_IMAGES_DIR": str(tmp_path / "generated_images"),
    }
    cfg.update(overrides)
    s = Settings(**cfg)
    for k in ("groq_api_key", "sarvam_api_key", "pollinations_api_key", "jina_api_key", "tavily_api_key"):
        if not overrides.get(k.upper()):
            setattr(s, k, "")
    return s


def test_deepseek_completely_removed_and_unsupported() -> None:
    s = Settings(GROQ_API_KEY="", SARVAM_API_KEY="", POLLINATIONS_API_KEY="", JINA_API_KEY="")
    assert not hasattr(s, "deepseek_api_key")
    assert not hasattr(s, "is_deepseek_configured")
    assert not hasattr(s, "default_deepseek_model")

    router = MultiProviderLLMService(
        settings=s,
        groq=GroqClientService(s),
        sarvam=SarvamClientService(s),
    )
    with pytest.raises(UnsupportedProviderError) as exc_info:
        router.resolve_provider_and_model(requested_provider="deepseek")
    assert exc_info.value.status_code == 400
    assert "deepseek" not in exc_info.value.message.split("'")[-2:]  # only echoed in invalid input token


def test_request_classification_matrix() -> None:
    # 1. Natural-language image generation (including broad phrasing & noun-with-app banners)
    galaxy = classify_request("Generate a futuristic galaxy with a floating golden chakra")
    assert galaxy.category == "image_generation"
    assert galaxy.width == 1024 and galaxy.height == 1024
    assert "futuristic galaxy with a floating golden chakra" in galaxy.image_prompt.lower()

    pic = classify_request("Show me a picture of a peaceful mountain sunrise")
    assert pic.category == "image_generation"

    banner = classify_request("Create a cyberpunk banner image for a Python conference")
    assert banner.category == "image_generation"

    # Explicit source code asks MUST route to coding, not image generation
    svg_code = classify_request("Write SVG code for a blue glowing circle")
    assert svg_code.category == "coding"

    # 2. Aspect ratios extracted accurately
    wide = classify_request("Create a cyberpunk city skyline wallpaper 16:9")
    assert wide.category == "image_generation"
    assert wide.width == 1280 and wide.height == 720

    tall = classify_request("Draw a mystical lotus portrait 9:16")
    assert tall.category == "image_generation"
    assert tall.width == 768 and tall.height == 1024

    # 3. Code requests must NEVER misclassify as image generation
    code_req = classify_request("Generate a Python FastAPI endpoint for user login")
    assert code_req.category == "coding"

    # 4. Complex mathematics -> complex_math
    math_req = classify_request("Solve the quadratic equation x^2 - 5x + 6 = 0 and prove the roots")
    assert math_req.category == "complex_math"

    # 5. Fast Q&A -> fast_qa
    fast_req = classify_request("What is the boiling point of water?")
    assert fast_req.category == "fast_qa"

    # 6. Prior generated image follow-up modification -> image_edit
    edit_req = classify_request(
        "Make the golden chakra brighter and add glowing nebula rings",
        has_prior_generated_image=True,
    )
    assert edit_req.category == "image_edit"

    # 7. Attached image understanding -> image_understanding
    vision_req = classify_request(
        "What objects and colors are shown in this image?",
        attached_images=[{"id": "img1", "mime_type": "image/png", "filename": "sample.png"}],
    )
    assert vision_req.category == "image_understanding"


@pytest.mark.asyncio
async def test_intelligent_model_selection_and_fallback(tmp_path: Path) -> None:
    s = _isolated_settings(tmp_path, GROQ_API_KEY=TEST_GROQ_KEY, SARVAM_API_KEY=TEST_SARVAM_KEY)

    class _FakeGroq(GroqClientService):
        is_configured = True
        last_live_error = None

        async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
            return [
                {"id": "openai/gpt-oss-120b", "provider": "groq", "tier": "reasoning", "available": True},
                {"id": "qwen/qwen3.8-27b", "provider": "groq", "tier": "reasoning", "available": True},
                {"id": "openai/gpt-oss-20b", "provider": "groq", "tier": "fast", "available": True},
            ]

    class _FakeSarvam(SarvamClientService):
        is_configured = True
        last_live_error = None

        async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
            return [
                {"id": "sarvam-105b", "provider": "sarvam", "tier": "reasoning", "available": True},
                {"id": "sarvam-105b-conversations", "provider": "sarvam", "tier": "fast", "available": True},
            ]

    router = MultiProviderLLMService(settings=s, groq=_FakeGroq(s), sarvam=_FakeSarvam(s))

    p_fast = await router.plan_execution(requested_model=AUTO_MODE_ID, user_message="Hi, what is 2+2?")
    assert p_fast.primary_provider == "groq" and p_fast.primary_model in (
        "openai/gpt-oss-20b",
        "qwen/qwen3.8-27b",
        "allam-2-7b",
    )

    p_voice = await router.plan_execution(requested_model=AUTO_MODE_ID, user_message="Hello", voice_mode=True)
    assert p_voice.primary_provider == "groq" and p_voice.primary_model == "openai/gpt-oss-20b"

    p_code = await router.plan_execution(requested_model=AUTO_MODE_ID, user_message="Write a Python async rate limiter")
    assert p_code.primary_provider == "groq" and p_code.primary_model == "openai/gpt-oss-120b"

    p_math = await router.plan_execution(requested_model=AUTO_MODE_ID, user_message="Solve the integral of x*sin(x) step by step")
    assert p_math.primary_provider == "groq" and p_math.primary_model == "qwen/qwen3.8-27b"

    p_indic = await router.plan_execution(requested_model=AUTO_MODE_ID, user_message="தமிழ் இலக்கியம் பற்றி சொல்லுங்கள்")
    assert p_indic.primary_provider == "sarvam"

    # Automatic fallback picks capability-matched alternate healthy provider
    fb_code = router.get_auto_fallback(p_code, "groq")
    assert fb_code == ("sarvam", "sarvam-105b")
    assert router.get_auto_fallback(p_indic, "sarvam")[0] == "groq"


def test_unified_chat_image_generation_progress_edit_vision_and_security(tmp_path: Path) -> None:
    png_gen = _make_png_bytes((255, 200, 40), (128, 128))
    png_edit = _make_png_bytes((255, 110, 20), (128, 128))
    settings = _isolated_settings(
        tmp_path,
        GROQ_API_KEY=TEST_GROQ_KEY,
        SARVAM_API_KEY=TEST_SARVAM_KEY,
        POLLINATIONS_API_KEY=TEST_POLL_KEY,
    )
    app = create_app(settings=settings)

    seen_calls: list[str] = []

    def poll_handler(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("Authorization") == f"Bearer {TEST_POLL_KEY}"
        seen_calls.append(f"{req.method} {req.url.path}")
        if req.url.path == "/text/models":
            return httpx.Response(
                200,
                json=[
                    {
                        "name": "openai/gpt-5.4-nano",
                        "title": "GPT-5.4 Nano",
                        "input_modalities": ["text", "image"],
                        "output_modalities": ["text"],
                        "paid_only": False,
                    },
                    {
                        "name": "deepseek/deepseek-v4.1-flash",
                        "title": "DeepSeek Blocked",
                        "input_modalities": ["text"],
                        "output_modalities": ["text"],
                        "paid_only": False,
                    },
                ],
            )
        if req.url.path == "/image/models":
            return httpx.Response(
                200,
                json=[
                    {
                        "name": "black-forest-labs/flux.1-schnell",
                        "title": "FLUX.1 Schnell",
                        "input_modalities": ["text"],
                        "output_modalities": ["image"],
                        "paid_only": False,
                    },
                    {
                        "name": "black-forest-labs/flux.2-klein-4b",
                        "title": "FLUX.2 Klein 4B",
                        "input_modalities": ["text", "image"],
                        "output_modalities": ["image"],
                        "paid_only": False,
                    },
                ],
            )
        if req.url.path.startswith("/image/"):
            return httpx.Response(200, content=png_gen, headers={"content-type": "image/png"})
        if req.url.path == "/v1/images/edits":
            return httpx.Response(
                200,
                json={"created": 1, "data": [{"b64_json": base64.b64encode(png_edit).decode("ascii")}]},
            )
        if req.url.path == "/v1/chat/completions":
            body = json.loads(req.content.decode("utf-8"))
            content_parts = body["messages"][-1]["content"]
            img_parts = [p for p in content_parts if isinstance(p, dict) and p.get("type") == "image_url"]
            assert len(img_parts) >= 1
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": f"I see {len(img_parts)} attached image(s) with vibrant cyan geometry and readable text."
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 14},
                },
            )
        return httpx.Response(404)

    class _FakeChatGroq(GroqClientService):
        is_configured = True
        last_live_error = None

        async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
            return [
                {
                    "id": "openai/gpt-oss-120b",
                    "label": "GPT-OSS 120B",
                    "owned_by": "OpenAI",
                    "provider": "groq",
                    "tier": "reasoning",
                    "available": True,
                },
                {
                    "id": "openai/gpt-oss-20b",
                    "label": "GPT-OSS 20B",
                    "owned_by": "OpenAI",
                    "provider": "groq",
                    "tier": "fast",
                    "available": True,
                },
            ]

        async def complete_json(self, **_kwargs: Any) -> str:
            return '{"agent_id": "conversational", "collaborate_with": null, "reason": "Unified dialogue"}'

        async def complete_text(self, **_kwargs: Any) -> str:
            return "Unified context summary."

        async def stream_chat(self, *, messages: list[dict[str, str]], model: str | None = None, **_kwargs: Any) -> AsyncIterator[StreamToken]:
            joined = " ".join(m.get("content", "") for m in messages)
            reply = (
                "Remembered your galaxy project clearly!"
                if "follow-up" in joined.lower()
                else f"Unified reply using {model}."
            )
            yield StreamToken(delta=reply)
            yield StreamToken(delta="", prompt_tokens=20, completion_tokens=8, is_final=True)

    with TestClient(app) as client:
        authenticate_test_client(client, app)
        app.state.pollinations._transport = httpx.MockTransport(poll_handler)
        fake_groq = _FakeChatGroq(settings)
        app.state.groq = fake_groq
        app.state.orchestrator.groq = fake_groq
        app.state.provider_manager.sync_clients(groq=fake_groq)
        app.state.provider_router.sync_clients(groq=fake_groq)

        # 1. Health & Providers contain zero DeepSeek and zero leaked API secrets
        health = client.get("/api/health").json()
        assert "deepseek_configured" not in health
        assert health["groq_configured"] is True and health["pollinations_configured"] is True

        prov_payload = client.get("/api/providers").json()
        prov_ids = {p["id"] for p in prov_payload["providers"]}
        assert prov_ids == {"groq", "sarvam", "pollinations", "jina"}
        assert prov_payload["primary_model"]["id"] == "openai/gpt-oss-120b"
        assert prov_payload["primary_model"]["provider_name"] == "Groq"
        assert "coding" in prov_payload["primary_model"]["purpose"].lower()

        # Unified /api/models includes Groq + Pollinations chat/vision models & excludes DeepSeek
        unified_models = client.get("/api/models").json()
        unified_ids = {m["id"] for m in unified_models}
        assert "openai/gpt-oss-120b" in unified_ids
        assert "openai/gpt-5.4-nano" in unified_ids
        assert not any("deepseek" in mid.lower() for mid in unified_ids)

        # 2. Natural-language image generation directly inside /api/chat/stream
        gen_stream = client.post(
            "/api/chat/stream",
            json={"message": "Generate a futuristic galaxy with a floating golden chakra"},
        )
        assert gen_stream.status_code == 200
        events = _parse_sse(gen_stream.text)
        progress_evs = [d for ev, d in events if ev == "image_progress"]
        assert len(progress_evs) >= 3
        assert progress_evs[0]["status"] == "Understanding your prompt."
        # Progress never shows 100% until final completion step
        assert all(p["progress"] < 100 for p in progress_evs[:-1])
        assert progress_evs[-1]["progress"] == 100

        done_gen = next(d for ev, d in events if ev == "done")
        conv_id = done_gen["conversation_id"]
        img_meta = done_gen["message"]["metadata"]["generated_image"]
        assert img_meta["url"].startswith("/api/images/")
        assert client.get(img_meta["url"]).content == png_gen
        dl_res = client.get(img_meta["download_url"])
        assert "attachment;" in dl_res.headers.get("content-disposition", "")

        # 3. Follow-up image modification in the same conversation triggers /v1/images/edits
        edit_stream = client.post(
            "/api/chat/stream",
            json={
                "conversation_id": conv_id,
                "message": "Make the golden chakra brighter and add glowing rings",
            },
        )
        assert edit_stream.status_code == 200
        edit_events = _parse_sse(edit_stream.text)
        done_edit = next(d for ev, d in edit_events if ev == "done")
        edited_url = done_edit["message"]["metadata"]["generated_image"]["url"]
        assert client.get(edited_url).content == png_edit
        assert "POST /v1/images/edits" in seen_calls

        # 4. Upload MULTIPLE images (PNG + JPG), inspect raw preview endpoint, and run Vision even when manual text model is selected
        upload_res = client.post(
            "/api/documents/upload",
            files={"file": ("cyan_sample.png", _make_png_bytes((0, 180, 255)), "image/png")},
        )
        assert upload_res.status_code == 201, upload_res.text
        doc_id = upload_res.json()["id"]

        buf_jpg = io.BytesIO()
        Image.new("RGB", (64, 64), color=(240, 120, 40)).save(buf_jpg, format="JPEG")
        upload_jpg = client.post(
            "/api/documents/upload",
            files={"file": ("amber_photo.jpg", buf_jpg.getvalue(), "image/jpeg")},
        )
        assert upload_jpg.status_code == 201, upload_jpg.text
        doc_jpg_id = upload_jpg.json()["id"]

        raw_img_res = client.get(f"/api/documents/{doc_id}/file")
        assert raw_img_res.status_code == 200
        assert raw_img_res.headers.get("content-type", "").startswith("image/png")

        vision_stream = client.post(
            "/api/chat/stream",
            json={
                "message": "Extract text and compare these two images",
                "provider": "groq",
                "model": "openai/gpt-oss-120b",
                "document_ids": [doc_id, doc_jpg_id],
            },
        )
        assert vision_stream.status_code == 200
        vision_events = _parse_sse(vision_stream.text)
        done_vision = next(d for ev, d in vision_events if ev == "done")
        assert "2 attached image(s)" in done_vision["message"]["content"]
        assert "POST /v1/chat/completions" in seen_calls

        # Even if user manually picked a text model, image generation still renders an image instead of code
        manual_img_stream = client.post(
            "/api/chat/stream",
            json={
                "message": "Draw a glowing golden phoenix",
                "provider": "groq",
                "model": "openai/gpt-oss-120b",
            },
        )
        manual_img_done = next(d for ev, d in _parse_sse(manual_img_stream.text) if ev == "done")
        assert manual_img_done["message"]["metadata"]["generated_image"]["url"].startswith("/api/images/")

        # 5. Multi-turn text follow-up preserves context cleanly
        follow_res = client.post(
            "/api/chat/stream",
            json={"conversation_id": conv_id, "message": "This is a follow-up question about my project"},
        )
        assert follow_res.status_code == 200
        assert "Remembered your galaxy project clearly!" in follow_res.text

        # Zero secret leaks anywhere in API payloads
        dumped_all = json.dumps(health) + json.dumps(unified_models) + gen_stream.text + edit_stream.text + vision_stream.text
        for secret in (TEST_POLL_KEY, TEST_GROQ_KEY, TEST_SARVAM_KEY):
            assert secret not in dumped_all


def test_unconfigured_image_provider_explains_unavailable_instead_of_code(tmp_path: Path) -> None:
    s = _isolated_settings(tmp_path, GROQ_API_KEY=TEST_GROQ_KEY, POLLINATIONS_API_KEY="")
    app = create_app(settings=s)
    with TestClient(app) as client:
        authenticate_test_client(client, app)
        res = client.post("/api/chat/stream", json={"message": "Create an image of a starry night"})
        assert res.status_code == 200
        events = _parse_sse(res.text)
        err_ev = next(d for ev, d in events if ev == "error")
        assert err_ev["code"] == "POLLINATIONS_NOT_CONFIGURED"
        assert "unavailable" in err_ev["message"].lower()
        assert "<svg" not in res.text.lower()
