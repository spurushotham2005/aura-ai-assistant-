"""Group E tests: authenticated user token usage, cross-provider quotas, reservations, admin overrides, and /api/auth/usage."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
from httpx import ASGITransport

from app.core.config import Settings
from app.main import create_app
from app.services.groq_client import StreamToken


class _FakeLLM:
    def __init__(self, provider: str, *, prompt_tok: int = 120, comp_tok: int = 80) -> None:
        self.provider = provider
        self.is_configured = True
        self.last_live_error = None
        self.prompt_tok = prompt_tok
        self.comp_tok = comp_tok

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
        yield StreamToken(delta=f"reply from {self.provider}")
        yield StreamToken(delta="!", prompt_tokens=self.prompt_tok, completion_tokens=self.comp_tok, is_final=True)

    async def close(self) -> None:
        return None


def _settings(tmp: str) -> Settings:
    return Settings(
        APP_ENV="development",
        DATABASE_URL="",
        DATABASE_PATH=str(Path(tmp) / "quotas.db"),
        UPLOAD_DIR=str(Path(tmp) / "uploads"),
        GROQ_API_KEY="fake-groq",
        SARVAM_API_KEY="fake-sarvam",
        REQUIRE_EMAIL_VERIFICATION=False,
        AUTH_SECRET_KEY="test-group-e-secret-key-at-least-32-bytes-long",
        FOUNDER_ADMIN_EMAIL="founder@example.com",
        FOUNDER_NAME="Founder",
        FOUNDER_ADMIN_PASSWORD="FounderPassword!123",
    )


def test_user_token_usage_cross_provider_limits_admin_exempt_and_overrides():
    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(_settings(tmp))
            async with app.router.lifespan_context(app):
                g = _FakeLLM("groq", prompt_tok=120, comp_tok=80)
                s = _FakeLLM("sarvam", prompt_tok=150, comp_tok=50)
                app.state.groq = g
                app.state.sarvam = s
                app.state.provider_router.sync_clients(groq=g, sarvam=s)
                app.state.provider_manager.sync_clients(groq=g, sarvam=s)

                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://testserver"
                ) as client:
                    # Unauthenticated usage endpoint blocked
                    assert (await client.get("/api/auth/usage")).status_code == 401

                    # Register standard user
                    reg = await client.post(
                        "/api/auth/register/email",
                        json={
                            "full_name": "Quota User",
                            "email": "quser@example.com",
                            "password": "StrongPassword!1",
                            "confirm_password": "StrongPassword!1",
                        },
                    )
                    assert reg.status_code == 201
                    user_id = reg.json()["user"]["id"]
                    user_csrf = reg.json()["csrf_token"]

                    # User cannot access admin quota endpoints
                    assert (await client.get("/api/admin/quotas")).status_code == 403

                    # Send 1 chat via groq (200 tokens) + 1 chat via sarvam (200 tokens)
                    r1 = await client.post(
                        "/api/chat",
                        headers={"X-CSRF-Token": user_csrf},
                        json={"message": "Hello Groq", "provider": "groq"},
                    )
                    assert r1.status_code == 200
                    r2 = await client.post(
                        "/api/chat",
                        headers={"X-CSRF-Token": user_csrf},
                        json={"message": "Hello Sarvam", "provider": "sarvam"},
                    )
                    assert r2.status_code == 200

                    # Verify accurate cross-provider usage totals (zero double counting)
                    u1 = await client.get("/api/auth/usage")
                    assert u1.status_code == 200
                    udata = u1.json()
                    assert udata["daily_usage"] == 400
                    assert udata["monthly_usage"] == 400
                    assert udata["prompt_tokens"] == 270
                    assert udata["completion_tokens"] == 130
                    assert len(udata["by_provider"]) == 2
                    assert udata["daily_reserved"] == 0

                    # Admin lowers user's daily cap via override to 350 -> next request MUST return 429 regardless of provider!
                    await client.post("/api/auth/logout")
                    adm = await client.post(
                        "/api/auth/login/email",
                        json={"email": "founder@example.com", "password": "FounderPassword!123"},
                    )
                    assert adm.status_code == 200
                    adm_csrf = adm.json()["csrf_token"]

                    adm_usage = await client.get("/api/auth/usage")
                    assert adm_usage.status_code == 200
                    assert adm_usage.json()["exempt"] is True

                    ov = await client.patch(
                        f"/api/admin/users/{user_id}/quota",
                        headers={"X-CSRF-Token": adm_csrf},
                        json={"daily_token_limit": 350, "monthly_token_limit": 5000, "exempt": False},
                    )
                    assert ov.status_code == 200

                    # Admin quota overview includes user & provider stats & guest summary
                    q_over = await client.get("/api/admin/quotas")
                    assert q_over.status_code == 200
                    assert len(q_over.json()["users_usage"]) >= 1
                    assert "guest_summary" in q_over.json()

                    # Update global quota settings
                    qs = await client.patch(
                        "/api/admin/quotas/settings",
                        headers={"X-CSRF-Token": adm_csrf},
                        json={"user_daily_tokens": 20000, "image_token_cost": 3500},
                    )
                    assert qs.status_code == 200
                    assert qs.json()["settings"]["user_daily_tokens"] == 20000
                    assert qs.json()["settings"]["image_token_cost"] == 3500

                    # Log back in as standard user -> switching providers STILL blocked (429)!
                    await client.post("/api/auth/logout")
                    ul = await client.post(
                        "/api/auth/login/email",
                        json={"email": "quser@example.com", "password": "StrongPassword!1"},
                    )
                    assert ul.status_code == 200
                    user_csrf2 = ul.json()["csrf_token"]

                    blocked_sarvam = await client.post(
                        "/api/chat",
                        headers={"X-CSRF-Token": user_csrf2},
                        json={"message": "Bypass attempt", "provider": "sarvam"},
                    )
                    assert blocked_sarvam.status_code == 429
                    assert blocked_sarvam.json()["error"]["code"] == "TOKEN_QUOTA_EXCEEDED"

                    blocked_img = await client.post(
                        "/api/images/generate",
                        headers={"X-CSRF-Token": user_csrf2},
                        json={"prompt": "A mountain"},
                    )
                    assert blocked_img.status_code == 429
                    assert blocked_img.json()["error"]["code"] == "TOKEN_QUOTA_EXCEEDED"

                    # Ensure no leaked reservations remained
                    async with app.state.db.conn.execute("SELECT COUNT(*) FROM quota_reservations") as c:
                        assert int((await c.fetchone())[0]) == 0

    asyncio.run(_run())
