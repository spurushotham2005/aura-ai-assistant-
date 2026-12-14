"""Stage 12 tests: persistent login rate limiting, IP/proxy defenses, concurrency race safety, challenges, Admin console & OAuth preservation."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.delivery_providers import (
    EmailDeliveryService,
    GoogleOAuthService,
    SmsDeliveryService,
)
from app.services.security import resolve_client_ip
from tests.test_stage11_auth_admin import (
    _build_stage11_settings,
    _extract_6digit_code,
    _int_to_b64url,
)


def _async_csrf_headers(client: httpx.AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("aura_csrf") or ""}


def _solve_challenge_prompt(prompt: str) -> str:
    m = re.search(r"(\d+)\s*\+\s*(\d+)", prompt)
    assert m, f"Unexpected challenge prompt format: {prompt}"
    return str(int(m.group(1)) + int(m.group(2)))


def _seed_verified_user(
    tmp_path: Path,
    *,
    email: str = "user@example.com",
    password: str = "StrongPass123!",
    phone_number: str | None = None,
    **extra_settings: Any,
) -> Settings:
    sent_emails: list[dict[str, Any]] = []

    def resend_handler(req: httpx.Request) -> httpx.Response:
        sent_emails.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"id": "em_1"})

    settings = _build_stage11_settings(
        tmp_path,
        RESEND_API_KEY="re_test_valid",
        FRONTEND_ORIGIN="http://localhost:5173",
        **extra_settings,
    )
    app = create_app(settings=settings)
    with TestClient(app) as init_client:
        app.state.email_service = EmailDeliveryService(settings, transport=httpx.MockTransport(resend_handler))
        payload: dict[str, Any] = {
            "full_name": "Stage12 Tester",
            "email": email,
            "password": password,
            "confirm_password": password,
        }
        if phone_number:
            payload["phone_number"] = phone_number
        reg = init_client.post("/api/auth/register/email", json=payload)
        assert reg.status_code == 201
        code = _extract_6digit_code(sent_emails[-1]["text"])
        ver = init_client.post("/api/auth/verify-email", json={"email": email, "code": code})
        assert ver.status_code == 200
        init_client.post("/api/auth/logout")
    return settings


async def test_login_lockout_lifecycle_uniform_enumeration_and_proxy_handling(tmp_path: Path) -> None:
    """Covers Scenarios 1, 2, 3, 4: 4 allowed failures, 5th 429 block, 60s expiry, success reset, uniform unknown email, and trusted proxies."""
    # Scenario 1b: Trusted proxy resolution checks (ignores spoofed headers unless request came from trusted proxy)
    assert (
        resolve_client_ip(
            "198.51.100.9",
            "203.0.113.1",
            trust_proxy_headers=False,
            trusted_proxies=["127.0.0.1"],
        )
        == "198.51.100.9"
    )
    assert (
        resolve_client_ip(
            "198.51.100.9",
            "203.0.113.1",
            trust_proxy_headers=True,
            trusted_proxies=["127.0.0.1"],
        )
        == "198.51.100.9"
    )
    assert (
        resolve_client_ip(
            "127.0.0.1",
            "8.8.8.8, 198.51.100.55, 10.0.0.12",
            trust_proxy_headers=True,
            trusted_proxies=["127.0.0.1", "10.0.0.0/8"],
        )
        == "198.51.100.55"
    )

    settings = _seed_verified_user(
        tmp_path,
        email="alice12@example.com",
        password="CorrectPassword9!",
        TRUST_PROXY_HEADERS=False,
    )
    app = create_app(settings=settings)
    base_time = time.time()

    async with app.router.lifespan_context(app):
        app.state.auth_rate_limiter._now = lambda: base_time  # type: ignore[method-assign]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.20", 50000)),
            base_url="http://testserver",
        ) as client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.21", 50001)),
            base_url="http://testserver",
        ) as ghost_client:
            # Scenario 4: 3 failed attempts followed by 1 successful login MUST reset the counter
            for i in range(3):
                r = await client.post(
                    "/api/auth/login/email",
                    json={"email": "alice12@example.com", "password": f"Wrong{i}!!"},
                )
                assert r.status_code == 401
                assert r.json()["error"]["details"]["remaining_attempts"] == 3 - i

            ok = await client.post(
                "/api/auth/login/email",
                json={"email": "alice12@example.com", "password": "CorrectPassword9!"},
            )
            assert ok.status_code == 200
            assert (await client.post("/api/auth/logout")).status_code == 200

            # Counter was reset -> user gets all 4 attempts fresh again
            # Spoofed X-Forwarded-For headers must be ignored because TRUST_PROXY_HEADERS=False
            for i in range(4):
                r = await client.post(
                    "/api/auth/login/email",
                    json={"email": "alice12@example.com", "password": "WrongAgain!"},
                    headers={"X-Forwarded-For": f"203.0.113.{i + 1}"},
                )
                assert r.status_code == 401
                assert r.json()["error"]["code"] == "INVALID_CREDENTIALS"
                assert r.json()["error"]["details"]["remaining_attempts"] == 3 - i

            # Scenario 2: 5th attempt within 60s blocked (429) even with VALID password and spoofed X-Forwarded-For
            blocked = await client.post(
                "/api/auth/login/email",
                json={"email": "alice12@example.com", "password": "CorrectPassword9!"},
                headers={"X-Forwarded-For": "203.0.113.250"},
            )
            assert blocked.status_code == 429
            assert blocked.json()["error"]["code"] == "LOGIN_TEMPORARILY_BLOCKED"
            assert int(blocked.headers["Retry-After"]) > 0
            assert blocked.json()["error"]["details"]["retry_after_seconds"] > 0

            # Non-existent email returns identical 401 sequence -> 429 block (no account enumeration)
            for i in range(4):
                gr = await ghost_client.post(
                    "/api/auth/login/email",
                    json={"email": "nobody@example.com", "password": "WrongPassword1!"},
                )
                assert gr.status_code == 401
                assert gr.json()["error"]["code"] == "INVALID_CREDENTIALS"
                assert gr.json()["error"]["details"]["remaining_attempts"] == 3 - i
            ghost_blocked = await ghost_client.post(
                "/api/auth/login/email",
                json={"email": "nobody@example.com", "password": "WrongPassword1!"},
            )
            assert ghost_blocked.status_code == 429

            # Scenario 3: After 60 seconds lockout expires, valid login succeeds immediately
            app.state.auth_rate_limiter._now = lambda: base_time + 61  # type: ignore[method-assign]
            unlocked = await client.post(
                "/api/auth/login/email",
                json={"email": "alice12@example.com", "password": "CorrectPassword9!"},
            )
            assert unlocked.status_code == 200
            assert unlocked.json()["user"]["email"] == "alice12@example.com"


async def test_concurrent_simultaneous_login_attempts_are_atomically_capped(tmp_path: Path) -> None:
    """Covers Scenario 5: Parallel concurrent login requests cannot exceed 4 evaluated password attempts."""
    settings = _seed_verified_user(
        tmp_path,
        email="race@example.com",
        password="RacePassword9!",
        IP_LOGIN_MAX_ATTEMPTS=20,  # isolate account concurrency limit of 4
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.33", 50002)),
            base_url="http://testserver",
        ) as ac:

            async def send_wrong(idx: int) -> int:
                res = await ac.post(
                    "/api/auth/login/email",
                    json={"email": "race@example.com", "password": f"WrongRace{idx}!"},
                )
                return res.status_code

            statuses = list(await asyncio.gather(*(send_wrong(i) for i in range(8))))

        count_401 = sum(1 for s in statuses if s == 401)
        count_429 = sum(1 for s in statuses if s == 429)
        assert count_401 == 4, f"Expected strictly 4 401 responses, got {statuses}"
        assert count_429 == 4, f"Expected remaining 4 blocked with 429, got {statuses}"

        # Verify in_flight_count drained cleanly back to 0 in SQLite
        con = sqlite3.connect(settings.database_path)
        leftover = con.execute("SELECT SUM(in_flight_count) FROM auth_rate_limits").fetchone()[0]
        con.close()
        assert (leftover or 0) == 0


async def test_email_switching_challenge_and_ip_block(tmp_path: Path) -> None:
    """Covers IP credential stuffing across multiple emails, CAPTCHA verification challenge, and replay block."""
    settings = _seed_verified_user(
        tmp_path,
        email="target1@example.com",
        password="TargetPassword9!",
        IP_LOGIN_MAX_ATTEMPTS=8,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.44", 50003)),
            base_url="http://testserver",
        ) as client:
            # 3 distinct accounts probed from the same IP triggers security challenge on next attempt
            for idx in range(3):
                r = await client.post(
                    "/api/auth/login/email",
                    json={"email": f"probe{idx}@example.com", "password": "BadPassword1!"},
                )
                assert r.status_code == 401

            challenge_res = await client.post(
                "/api/auth/login/email",
                json={"email": "target1@example.com", "password": "TargetPassword9!"},
            )
            assert challenge_res.status_code == 403
            err = challenge_res.json()["error"]
            assert err["code"] == "CHALLENGE_REQUIRED"
            token = err["details"]["challenge_token"]
            prompt = err["details"]["challenge_prompt"]

            # Wrong challenge answer rejected
            bad_ans = await client.post(
                "/api/auth/login/email",
                json={
                    "email": "target1@example.com",
                    "password": "TargetPassword9!",
                    "challenge_token": token,
                    "challenge_answer": "99999",
                },
            )
            assert bad_ans.status_code == 403

            # Solve fresh challenge + valid password succeeds
            fresh_token = bad_ans.json()["error"]["details"]["challenge_token"]
            fresh_answer = _solve_challenge_prompt(bad_ans.json()["error"]["details"]["challenge_prompt"])
            ok = await client.post(
                "/api/auth/login/email",
                json={
                    "email": "target1@example.com",
                    "password": "TargetPassword9!",
                    "challenge_token": fresh_token,
                    "challenge_answer": fresh_answer,
                },
            )
            assert ok.status_code == 200
            assert (await client.post("/api/auth/logout")).status_code == 200

            # Replay of consumed challenge token MUST fail
            replay = await client.post(
                "/api/auth/login/email",
                json={
                    "email": "probe4@example.com",
                    "password": "BadPassword1!",
                    "challenge_token": fresh_token,
                    "challenge_answer": fresh_answer,
                },
            )
            assert replay.status_code == 403

            # Burn remaining IP budget across varied emails -> IP temporary block (429) even on untouched accounts
            for idx in range(10):
                r = await client.post(
                    "/api/auth/login/email",
                    json={"email": f"stuff{idx}@example.com", "password": "BadPassword1!"},
                )
                if r.status_code == 403:
                    d = r.json()["error"]["details"]
                    r = await client.post(
                        "/api/auth/login/email",
                        json={
                            "email": f"stuff{idx}@example.com",
                            "password": "BadPassword1!",
                            "challenge_token": d["challenge_token"],
                            "challenge_answer": _solve_challenge_prompt(d["challenge_prompt"]),
                        },
                    )
                if r.status_code == 429:
                    assert r.json()["error"]["code"] == "LOGIN_TEMPORARILY_BLOCKED"
                    return
            raise AssertionError("Expected IP-level rate limit 429 after exceeding max IP attempts across emails")


async def test_admin_login_protection_stricter_console_limits_and_secret_free_logs(tmp_path: Path) -> None:
    """Covers Scenario 6: Founder login lockout parity, Admin console strict rate limits, and zero plaintext password logging."""
    sent_emails: list[dict[str, Any]] = []

    def resend_handler(req: httpx.Request) -> httpx.Response:
        sent_emails.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"id": "em_admin"})

    settings = _build_stage11_settings(
        tmp_path,
        RESEND_API_KEY="re_test_valid",
        FRONTEND_ORIGIN="http://localhost:5173",
    )
    app = create_app(settings=settings)
    base_time = time.time()

    async with app.router.lifespan_context(app):
        app.state.email_service = EmailDeliveryService(settings, transport=httpx.MockTransport(resend_handler))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.55", 50004)),
            base_url="http://testserver",
        ) as client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.77", 50005)),
            base_url="http://testserver",
        ) as probe_client:
            # Founder password setup via forgot-password reset flow
            fp = await client.post("/api/auth/forgot-password", json={"email": "purush361@gmail.com"})
            assert fp.status_code == 200
            m = re.search(r"reset-password\?token=([A-Za-z0-9_-]+)", sent_emails[-1]["text"])
            assert m
            rp = await client.post(
                "/api/auth/reset-password",
                json={
                    "token": m.group(1),
                    "new_password": "FounderPassword99!",
                    "confirm_password": "FounderPassword99!",
                },
            )
            assert rp.status_code == 200

            # Unauthenticated probes to /api/admin/* are strictly rate limited after 5 probes
            for _ in range(5):
                assert (await probe_client.get("/api/admin/overview")).status_code == 401
            assert (await probe_client.get("/api/admin/overview")).status_code == 429

            # Admin login obeys 4 failed attempt limit + 60s block identically to regular users
            app.state.auth_rate_limiter._now = lambda: base_time  # type: ignore[method-assign]
            secret_probe_pw = "SuperSecretWrongPass#42"
            for i in range(4):
                r = await client.post(
                    "/api/auth/login/email",
                    json={"email": "purush361@gmail.com", "password": secret_probe_pw},
                )
                assert r.status_code == 401
                assert r.json()["error"]["details"]["remaining_attempts"] == 3 - i

            assert (
                await client.post(
                    "/api/auth/login/email",
                    json={"email": "purush361@gmail.com", "password": "FounderPassword99!"},
                )
            ).status_code == 429

            # After 60s expiry, Founder logs in & stricter Admin mutation limit triggers after 20 mutations/60s
            app.state.auth_rate_limiter._now = lambda: base_time + 65  # type: ignore[method-assign]
            founder_ok = await client.post(
                "/api/auth/login/email",
                json={"email": "purush361@gmail.com", "password": "FounderPassword99!"},
            )
            assert founder_ok.status_code == 200
            assert founder_ok.json()["user"]["role"] == "SUPER_ADMIN"

            # Register normal user so admin has a valid mutation target
            u_res = await client.post(
                "/api/auth/register/email",
                json={
                    "full_name": "Target User",
                    "email": "target_admin@example.com",
                    "password": "UserPass123!",
                    "confirm_password": "UserPass123!",
                },
            )
            assert u_res.status_code == 201
            users_list = (await client.get("/api/admin/users")).json()
            uid = next(u["id"] for u in users_list if u["email"] == "target_admin@example.com")

            got_429_admin = False
            for _ in range(25):
                resp = await client.patch(
                    f"/api/admin/users/{uid}/status",
                    json={"status": "suspended", "reason": "Strict console limit check"},
                    headers=_async_csrf_headers(client),
                )
                if resp.status_code == 429:
                    got_429_admin = True
                    break
                assert resp.status_code == 200
            assert got_429_admin, "Admin Console mutations should enforce 20/min strict limit"

            # Secret-free security logs check
            con = sqlite3.connect(settings.database_path)
            events_dump = json.dumps(con.execute("SELECT message FROM system_events").fetchall())
            history_dump = json.dumps(con.execute("SELECT failure_reason FROM login_history").fetchall())
            con.close()
            assert secret_probe_pw not in events_dump
            assert secret_probe_pw not in history_dump
            assert "FounderPassword99" not in events_dump
            assert "FounderPassword99" not in history_dump


async def test_otp_password_reset_rate_limits_and_google_oauth_preserved(tmp_path: Path) -> None:
    """Covers Scenarios 7 & 8: OTP & password reset rate limiting + Google OAuth + Founder role preservation."""
    sent_sms: list[dict[str, str]] = []
    sent_emails: list[dict[str, Any]] = []

    def twilio_handler(req: httpx.Request) -> httpx.Response:
        params = parse_qs(req.content.decode("utf-8"))
        sent_sms.append({"to": params["To"][0], "body": params["Body"][0]})
        return httpx.Response(201, json={"sid": "SM_stage12"})

    def resend_handler(req: httpx.Request) -> httpx.Response:
        sent_emails.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"id": "em_12"})

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_numbers = private_key.public_key().public_numbers()
    jwk_entry = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": "g-k12",
        "n": _int_to_b64url(pub_numbers.n),
        "e": _int_to_b64url(pub_numbers.e),
    }

    def google_handler(req: httpx.Request) -> httpx.Response:
        if "oauth2.googleapis.com/token" in str(req.url):
            now = int(time.time())
            nonce = getattr(google_handler, "nonce", "")
            claims = {
                "iss": "https://accounts.google.com",
                "aud": "cid-12.apps.googleusercontent.com",
                "sub": "sub-google-12",
                "email": "purush361@gmail.com",
                "email_verified": True,
                "name": "S Purushotham",
                "iat": now,
                "exp": now + 300,
                "nonce": nonce,
            }
            id_tok = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "g-k12"})
            return httpx.Response(200, json={"access_token": "ya29.ok", "id_token": id_tok})
        return httpx.Response(200, json={"keys": [jwk_entry]})

    settings = _build_stage11_settings(
        tmp_path,
        RESEND_API_KEY="re_test_valid",
        TWILIO_ACCOUNT_SID="AC1234567890abcdef",
        TWILIO_AUTH_TOKEN="twilio-secret-token",
        TWILIO_PHONE_NUMBER="+15005550006",
        GOOGLE_CLIENT_ID="cid-12.apps.googleusercontent.com",
        GOOGLE_CLIENT_SECRET="GOCSPX-secret-12",
        GOOGLE_REDIRECT_URI="http://localhost:5173/auth/callback",
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        app.state.email_service = EmailDeliveryService(settings, transport=httpx.MockTransport(resend_handler))
        app.state.sms_service = SmsDeliveryService(settings, transport=httpx.MockTransport(twilio_handler))
        app.state.google_oauth_service = GoogleOAuthService(settings, transport=httpx.MockTransport(google_handler))

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.88", 50006)),
            base_url="http://testserver",
        ) as client, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.89", 50007)),
            base_url="http://testserver",
        ) as google_client:
            # Scenario 8a: Forgot-password rate limit enforced after max 5 email requests / 300s
            for _ in range(5):
                assert (
                    await client.post("/api/auth/forgot-password", json={"email": "resetlimit@example.com"})
                ).status_code == 200
            assert (
                await client.post("/api/auth/forgot-password", json={"email": "resetlimit@example.com"})
            ).status_code == 429

            # Scenario 8b: Phone OTP routes remain permanently disabled (410 Gone)
            otp_req = await client.post("/api/auth/login/phone/request-otp", json={"phone_number": "9741025568"})
            assert otp_req.status_code == 410
            assert otp_req.json()["error"]["code"] == "MOBILE_OTP_REMOVED"

            # Scenario 7: Google OAuth remains intact even after phone/email rate limit events
            start = await google_client.get("/api/auth/google/start")
            assert start.status_code == 200
            q = parse_qs(urlparse(start.json()["authorize_url"]).query)
            google_handler.nonce = q["nonce"][0]  # type: ignore[attr-defined]
            cb = await google_client.post(
                "/api/auth/google/callback",
                json={"code": "ok-code-12", "state": q["state"][0]},
            )
            assert cb.status_code == 200
            assert cb.json()["user"]["email"] == "purush361@gmail.com"
            assert cb.json()["user"]["role"] == "SUPER_ADMIN"
            assert (await google_client.get("/api/auth/me")).status_code == 200
            assert (await google_client.post("/api/auth/logout")).status_code == 200
            assert (await google_client.get("/api/auth/me")).status_code == 401
