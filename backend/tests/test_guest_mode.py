"""Tests for Guest Mode (Try Without Login), atomic cross-provider quota, conversion, and admin controls."""

from __future__ import annotations

import asyncio
import json
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from httpx import ASGITransport

from app.core.config import Settings
from app.db.auth_repository import AuthRepository
from app.db.database import translate_sqlite_sql_to_postgres
from app.main import create_app
from app.services.groq_client import StreamToken


class _FakeStreamLLM:
    """Fake configured provider client counting calls and streaming deterministic tokens."""

    def __init__(self, provider: str, *, fail: bool = False) -> None:
        self.provider = provider
        self.is_configured = True
        self.last_live_error = None
        self.fail = fail
        self.calls: list[dict] = []

    async def list_models(self, *, force_refresh: bool = False) -> list[dict]:
        return []

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.6,
        max_tokens: int = 900,
    ) -> AsyncIterator[StreamToken]:
        self.calls.append({"provider": self.provider, "model": model, "messages": messages})
        if self.fail:
            raise RuntimeError(f"{self.provider} upstream unavailable")
        yield StreamToken(delta=f"Hello from {self.provider}:{model}! ")
        yield StreamToken(delta="Done.", prompt_tokens=18, completion_tokens=7, is_final=True)

    async def close(self) -> None:
        return None


def _make_settings(tmp_dir: str) -> Settings:
    s = Settings(
        APP_ENV="development",
        DATABASE_URL="",
        DATABASE_PATH=str(Path(tmp_dir) / "test_guest.db"),
        UPLOAD_DIR=str(Path(tmp_dir) / "uploads"),
        GROQ_API_KEY="test-groq-placeholder",
        SARVAM_API_KEY="test-sarvam-placeholder",
        POLLINATIONS_API_KEY="",
        JINA_API_KEY="",
        GOOGLE_CLIENT_ID="test-google-client-id",
        GOOGLE_CLIENT_SECRET="test-google-secret",
        GOOGLE_REDIRECT_URI="http://localhost:8000/auth/google/callback",
        FOUNDER_ADMIN_EMAIL="founder@example.com",
        FOUNDER_NAME="Test Founder",
        FOUNDER_ADMIN_PASSWORD="FounderPassword!123",
        REQUIRE_EMAIL_VERIFICATION=False,
        AUTH_SECRET_KEY="test-session-secret-0123456789abcdef0123456789",
    )
    return s


def _attach_fake_llms(app, *, groq: _FakeStreamLLM, sarvam: _FakeStreamLLM) -> None:
    app.state.groq = groq
    app.state.sarvam = sarvam
    app.state.provider_router.sync_clients(groq=groq, sarvam=sarvam)
    app.state.provider_manager.sync_clients(groq=groq, sarvam=sarvam)


def _parse_sse(raw: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for frame in raw.split("\n\n"):
        if not frame.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for line in frame.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


def test_guest_mode_full_lifecycle_quota_persistence_and_conversion():
    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(tmp)
            app = create_app(settings)
            async with app.router.lifespan_context(app):
                fake_groq = _FakeStreamLLM("groq")
                fake_sarvam = _FakeStreamLLM("sarvam")
                _attach_fake_llms(app, groq=fake_groq, sarvam=fake_sarvam)

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://testserver"
                ) as client:
                    # 1. Public provider status exposes guest config cleanly
                    pstat = await client.get("/api/auth/providers-status")
                    assert pstat.status_code == 200
                    assert pstat.json()["guest_mode_enabled"] is True
                    assert pstat.json()["guest_request_limit"] == 5

                    # 2. Protected endpoints reject unauthenticated visitors
                    for protected in (
                        "/api/conversations",
                        "/api/memories",
                        "/api/documents",
                        "/api/productivity/items",
                        "/api/research/history",
                        "/api/admin/overview",
                        "/api/admin/guest",
                    ):
                        resp = await client.get(protected)
                        assert resp.status_code == 401, f"{protected} returned {resp.status_code}"

                    # 3. Start guest session (sets HttpOnly cookie)
                    start_res = await client.post("/api/guest/start")
                    assert start_res.status_code == 200
                    assert "aura_guest" in start_res.cookies
                    set_cookie_header = start_res.headers.get("set-cookie", "").lower()
                    assert "httponly" in set_cookie_header
                    guest_body = start_res.json()
                    assert guest_body["guest"] == {
                        "requests_used": 0,
                        "request_limit": 5,
                        "remaining": 5,
                        "exhausted": False,
                    }

                    # 4. Restricted features blocked WITHOUT consuming quota
                    img_res = await client.post(
                        "/api/guest/chat/stream",
                        json={"message": "Generate an image of a golden dragon"},
                    )
                    assert img_res.status_code == 403
                    assert img_res.json()["error"]["code"] == "GUEST_FEATURE_RESTRICTED"

                    doc_res = await client.post(
                        "/api/guest/chat/stream",
                        json={"message": "Summarize this", "document_ids": ["doc-1"]},
                    )
                    assert doc_res.status_code == 403
                    assert doc_res.json()["error"]["code"] == "GUEST_FEATURE_RESTRICTED"

                    research_res = await client.post(
                        "/api/guest/chat/stream",
                        json={"message": "Latest AI news", "research_mode": "deep"},
                    )
                    assert research_res.status_code == 403
                    assert research_res.json()["error"]["code"] == "GUEST_FEATURE_RESTRICTED"

                    ds_res = await client.post(
                        "/api/guest/chat/stream",
                        json={"message": "Hello", "provider": "deepseek"},
                    )
                    assert ds_res.status_code == 400

                    # Verify quota is still untouched (5 remaining)
                    chk0 = await client.get("/api/guest/session")
                    assert chk0.status_code == 200
                    assert chk0.json()["remaining"] == 5

                    # 5. Send 5 requests switching across groq, sarvam, auto, high, low
                    combos = [
                        {"message": "Hi 1", "provider": "groq", "model": "openai/gpt-oss-120b"},
                        {"message": "Hi 2", "provider": "sarvam", "model": "sarvam-105b"},
                        {"message": "Hi 3", "speed_mode": "aura-auto"},
                        {"message": "Hi 4", "speed_mode": "high"},
                        {"message": "Hi 5", "speed_mode": "low"},
                    ]
                    for idx, payload in enumerate(combos, start=1):
                        r = await client.post("/api/guest/chat/stream", json=payload)
                        assert r.status_code == 200, f"turn {idx} failed: {r.text}"
                        events = _parse_sse(r.text)
                        done_evs = [d for name, d in events if name == "done"]
                        assert len(done_evs) == 1
                        assert done_evs[0]["guest_usage"]["requests_used"] == idx
                        assert done_evs[0]["guest_usage"]["remaining"] == 5 - idx
                        assert done_evs[0]["guest_usage"]["exhausted"] is (idx == 5)

                        # Simulate page refresh persistence after turn 2
                        if idx == 2:
                            refreshed = await client.get("/api/guest/session")
                            assert refreshed.json()["active"] is True
                            assert refreshed.json()["requests_used"] == 2
                            assert refreshed.json()["remaining"] == 3
                            # Re-clicking Continue as Guest must NOT reset quota!
                            restart = await client.post("/api/guest/start")
                            assert restart.status_code == 200
                            assert restart.json()["guest"]["requests_used"] == 2
                            assert restart.json()["guest"]["remaining"] == 3

                    # 6. No conversations/messages persisted for guest
                    async with app.state.db.conn.execute("SELECT COUNT(*) FROM conversations") as c:
                        assert int((await c.fetchone())[0]) == 0
                    async with app.state.db.conn.execute("SELECT COUNT(*) FROM messages") as c:
                        assert int((await c.fetchone())[0]) == 0

                    # 7. 6th request is strictly blocked (429 GUEST_LIMIT_REACHED)
                    total_calls_before = len(fake_groq.calls) + len(fake_sarvam.calls)
                    blocked = await client.post(
                        "/api/guest/chat/stream",
                        json={"message": "One more please", "provider": "groq"},
                    )
                    assert blocked.status_code == 429
                    assert blocked.json()["error"]["code"] == "GUEST_LIMIT_REACHED"
                    assert blocked.json()["error"]["details"]["remaining"] == 0
                    assert len(fake_groq.calls) + len(fake_sarvam.calls) == total_calls_before

                    # 8. Register account converts guest session & clears guest cookie
                    reg = await client.post(
                        "/api/auth/register/email",
                        json={
                            "full_name": "Converted Visitor",
                            "email": "visitor@example.com",
                            "password": "StrongPassword!1",
                            "confirm_password": "StrongPassword!1",
                        },
                    )
                    assert reg.status_code == 201
                    reg_user_id = reg.json()["user"]["id"]
                    assert reg.json()["user"]["role"] == "USER"

                    # Guest cookie cleared / converted in DB
                    async with app.state.db.conn.execute(
                        "SELECT status, converted_user_id, requests_used FROM guest_sessions"
                    ) as c:
                        gs_row = await c.fetchone()
                    assert gs_row["status"] == "converted"
                    assert gs_row["converted_user_id"] == reg_user_id
                    assert int(gs_row["requests_used"]) == 5

                    # Regular user cannot access admin guest endpoints (403)
                    denied_admin = await client.get("/api/admin/guest")
                    assert denied_admin.status_code == 403

                    # Authenticated user can access their own conversations normally
                    convs_res = await client.get("/api/conversations")
                    assert convs_res.status_code == 200

                    # 9. Admin login verifies stats & updates settings
                    await client.post("/api/auth/logout")
                    adm_login = await client.post(
                        "/api/auth/login/email",
                        json={"email": "founder@example.com", "password": "FounderPassword!123"},
                    )
                    assert adm_login.status_code == 200
                    csrf = adm_login.json()["csrf_token"]

                    g_admin = await client.get("/api/admin/guest")
                    assert g_admin.status_code == 200
                    g_data = g_admin.json()
                    assert g_data["total_sessions"] == 1
                    assert g_data["converted_sessions"] == 1
                    assert g_data["total_requests"] == 5
                    assert g_data["total_tokens"] == 125
                    assert g_data["conversion_rate"] == 100.0
                    assert len(g_data["by_provider"]) >= 1

                    # Admin updates allowance and disables guest mode
                    patch_res = await client.patch(
                        "/api/admin/guest/settings",
                        headers={"X-CSRF-Token": csrf},
                        json={"enabled": False, "request_limit": 3},
                    )
                    assert patch_res.status_code == 200
                    assert patch_res.json()["enabled"] is False
                    assert patch_res.json()["request_limit"] == 3

                    # Starting a new guest session is now blocked (403)
                    await client.post("/api/auth/logout")
                    disabled_start = await client.post("/api/guest/start")
                    assert disabled_start.status_code == 403
                    assert disabled_start.json()["error"]["code"] == "GUEST_MODE_DISABLED"

    asyncio.run(_run())


def test_guest_concurrent_requests_atomic_cap_and_error_refund():
    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = _make_settings(tmp)
            app = create_app(settings)
            async with app.router.lifespan_context(app):
                fake_groq = _FakeStreamLLM("groq")
                fake_sarvam = _FakeStreamLLM("sarvam")
                _attach_fake_llms(app, groq=fake_groq, sarvam=fake_sarvam)

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://testserver"
                ) as client:
                    start_res = await client.post("/api/guest/start")
                    assert start_res.status_code == 200

                    # Fire 8 concurrent requests; strictly 5 must succeed, 3 must hit 429
                    responses = await asyncio.gather(
                        *[
                            client.post(
                                "/api/guest/chat/stream",
                                json={"message": f"Concurrent query {i}"},
                            )
                            for i in range(8)
                        ]
                    )
                    statuses = [r.status_code for r in responses]
                    assert statuses.count(200) == 5, f"unexpected statuses: {statuses}"
                    assert statuses.count(429) == 3, f"unexpected statuses: {statuses}"

                # Separate client: upstream failure refunds reserved request cleanly
                failing_groq = _FakeStreamLLM("groq", fail=True)
                failing_sarvam = _FakeStreamLLM("sarvam", fail=True)
                _attach_fake_llms(app, groq=failing_groq, sarvam=failing_sarvam)

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://testserver"
                ) as client2:
                    await client2.post("/api/guest/start")
                    err_res = await client2.post(
                        "/api/guest/chat/stream",
                        json={"message": "Will fail upstream"},
                    )
                    assert err_res.status_code == 200
                    events = _parse_sse(err_res.text)
                    error_evs = [d for name, d in events if name == "error"]
                    assert len(error_evs) == 1
                    assert error_evs[0]["guest_usage"]["requests_used"] == 0
                    assert error_evs[0]["guest_usage"]["remaining"] == 5

    asyncio.run(_run())


def test_guest_sql_postgres_translation_smoke():
    pg_refund = translate_sqlite_sql_to_postgres(
        """
        UPDATE guest_sessions
        SET requests_used = MAX(0, requests_used - 1),
            status = CASE WHEN MAX(0, requests_used - 1) >= ? THEN 'exhausted' ELSE 'active' END,
            updated_at = ?
        WHERE id = ? AND status IN ('active', 'exhausted')
        """
    )
    assert "GREATEST(0," in pg_refund
    assert "MAX(0," not in pg_refund
    assert "$1" in pg_refund and "$2" in pg_refund and "$3" in pg_refund
