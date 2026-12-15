"""Regression tests for login redirect loop fixes: CORS, concurrent expired-session refresh safety, and session restore."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from httpx import ASGITransport

from app.core.config import Settings
from app.main import create_app


def _make_prod_settings(tmp_dir: str) -> Settings:
    return Settings(
        APP_ENV="production",
        DATABASE_URL="",
        DATABASE_PATH=str(Path(tmp_dir) / "auth_loop_test.db"),
        UPLOAD_DIR=str(Path(tmp_dir) / "uploads"),
        FRONTEND_URL="https://aura-ai-assistant-ten.vercel.app",
        CORS_ORIGINS="https://aura-ai-assistant-ten.vercel.app",
        COOKIE_SAMESITE="none",
        COOKIE_SECURE="true",
        GOOGLE_CLIENT_ID="test-google-client-id",
        GOOGLE_CLIENT_SECRET="test-google-secret",
        GOOGLE_REDIRECT_URI="https://aura-ai-assistant-ten.vercel.app/auth/callback",
        REQUIRE_EMAIL_VERIFICATION=False,
        AUTH_SECRET_KEY="test-auth-loop-secret-key-at-least-32-bytes-long",
        FOUNDER_ADMIN_EMAIL="founder@example.com",
        FOUNDER_NAME="Test Founder",
        FOUNDER_ADMIN_PASSWORD="FounderPassword!123",
    )


def test_cors_allows_exact_vercel_origins_without_wildcard():
    with tempfile.TemporaryDirectory() as tmp:
        settings = _make_prod_settings(tmp)
        assert "*" not in settings.cors_origins
        assert "https://aura-ai-assistant-fgzjnsiti-atom-b7ee.vercel.app" in settings.cors_origins
        assert "https://aura-ai-assistant-ten.vercel.app" in settings.cors_origins

        app = create_app(settings)

        async def _run() -> None:
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://testserver"
                ) as client:
                    for origin in (
                        "https://aura-ai-assistant-fgzjnsiti-atom-b7ee.vercel.app",
                        "https://aura-ai-assistant-ten.vercel.app",
                    ):
                        r = await client.options(
                            "/api/auth/login/email",
                            headers={
                                "Origin": origin,
                                "Access-Control-Request-Method": "POST",
                                "Access-Control-Request-Headers": "content-type,x-csrf-token",
                            },
                        )
                        assert r.status_code == 200
                        assert r.headers.get("access-control-allow-origin") == origin
                        assert r.headers.get("access-control-allow-credentials") == "true"

                    evil = await client.options(
                        "/api/auth/login/email",
                        headers={
                            "Origin": "https://evil-attacker.vercel.app",
                            "Access-Control-Request-Method": "POST",
                        },
                    )
                    assert evil.headers.get("access-control-allow-origin") is None

        asyncio.run(_run())


def test_google_oauth_new_and_existing_concurrent_expired_refresh_reopen_logout_and_relogin():
    with tempfile.TemporaryDirectory() as tmp:
        settings = _make_prod_settings(tmp)
        app = create_app(settings)

        async def _run() -> None:
            async with app.router.lifespan_context(app):
                fake_claims = {
                    "sub": "google-sub-loop-1",
                    "email": "loopuser@example.com",
                    "full_name": "Loop Test User",
                    "avatar_url": "https://example.com/avatar.png",
                }
                with patch.object(
                    app.state.google_oauth_service,
                    "exchange_code_and_verify_id_token",
                    new=AsyncMock(return_value=fake_claims),
                ):
                    async with httpx.AsyncClient(
                        transport=ASGITransport(app=app), base_url="https://aura-ai-assistant-ten.vercel.app"
                    ) as client:
                        # A. New user signs in using Google OAuth
                        start = await client.get("/api/auth/google/start")
                        assert start.status_code == 200
                        from urllib.parse import parse_qs, urlparse
                        state = parse_qs(urlparse(start.json()["authorize_url"]).query)["state"][0]
                        cb = await client.post("/api/auth/google/callback", json={"code": "code-new", "state": state})
                        assert cb.status_code == 200
                        user_id_1 = cb.json()["user"]["id"]
                        assert cb.json()["authenticated"] is True
                        assert cb.json()["redirect_to"] == "/dashboard"
                        set_cookies = " | ".join(cb.headers.get_list("set-cookie")).lower()
                        assert "httponly" in set_cookies
                        assert "samesite=none" in set_cookies
                        assert "secure" in set_cookies

                        # C & D. Reach dashboard and refresh
                        sess = await client.get("/api/auth/session")
                        assert sess.status_code == 200 and sess.json()["authenticated"] is True
                        convs = await client.get("/api/conversations")
                        assert convs.status_code == 200

                        # Concurrent parallel GETs with expired access cookie + valid refresh cookie
                        # MUST NOT trip false replay revocation!
                        await app.state.db.conn.execute(
                            "UPDATE sessions SET expires_at = '2020-01-01T00:00:00+00:00' WHERE user_id = ?",
                            (user_id_1,),
                        )
                        await app.state.db.conn.commit()

                        parallel_res = await asyncio.gather(
                            client.get("/api/conversations"),
                            client.get("/api/documents"),
                            client.get("/api/memories"),
                            client.get("/api/productivity/items"),
                        )
                        assert all(r.status_code == 401 for r in parallel_res)

                        # Session row MUST still be unrevoked so single-flight refresh succeeds!
                        single_refresh = await client.post("/api/auth/refresh")
                        assert single_refresh.status_code == 200
                        assert single_refresh.json()["authenticated"] is True

                        # E. Subsequent navigation works
                        assert (await client.get("/api/conversations")).status_code == 200
                        assert (await client.get("/api/memories")).status_code == 200

                        # F. Close & reopen browser (drop session cookie, keep persistent refresh cookie)
                        client.cookies.delete("aura_session")
                        reopened = await client.get("/api/auth/session")
                        assert reopened.status_code == 200
                        assert reopened.json()["authenticated"] is True
                        assert reopened.json()["user"]["id"] == user_id_1

                        # G. Sign out revokes session and clears cookies
                        out = await client.post("/api/auth/logout")
                        assert out.status_code == 200
                        assert (await client.get("/api/auth/session")).json()["authenticated"] is False

                        # B & H. Existing user signs in again with Google — no duplicate account!
                        start2 = await client.get("/api/auth/google/start")
                        state2 = parse_qs(urlparse(start2.json()["authorize_url"]).query)["state"][0]
                        cb2 = await client.post("/api/auth/google/callback", json={"code": "code-existing", "state": state2})
                        assert cb2.status_code == 200
                        assert cb2.json()["user"]["id"] == user_id_1
                        assert (await client.get("/api/conversations")).status_code == 200

                        async with app.state.db.conn.execute(
                            "SELECT COUNT(*) FROM users WHERE LOWER(email) = 'loopuser@example.com'"
                        ) as c:
                            assert int((await c.fetchone())[0]) == 1

        asyncio.run(_run())
