"""Stage 11 unified auth tests: single login, refresh rotation, Founder auto-recognition, OAuth, OTP, RBAC & isolation."""

from __future__ import annotations

import base64
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.delivery_providers import (
    EmailDeliveryService,
    GoogleOAuthService,
    SmsDeliveryService,
)


def _int_to_b64url(val: int) -> str:
    raw = val.to_bytes((val.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _extract_6digit_code(text: str) -> str:
    m = re.search(r"\b(\d{6})\b", text)
    assert m, f"No 6-digit code found in: {text}"
    return m.group(1)


def _extract_reset_token(text: str) -> str:
    m = re.search(r"reset-password\?token=([A-Za-z0-9_-]+)", text)
    assert m, f"No reset token link found in: {text}"
    return m.group(1)


def _build_stage11_settings(tmp_path: Path, **extra: Any) -> Settings:
    db_path = extra.pop("DATABASE_PATH", str(tmp_path / "stage11.db"))
    upload_dir = extra.pop("UPLOAD_DIR", str(tmp_path / "uploads"))
    s = Settings(
        GROQ_API_KEY="",
        SARVAM_API_KEY="",
        JINA_API_KEY="",
        AUTH_SECRET_KEY="test-stage11-secret-key-at-least-32-bytes-long",
        DATABASE_PATH=db_path,
        UPLOAD_DIR=upload_dir,
        **extra,
    )
    s.groq_api_key = ""
    s.sarvam_api_key = ""
    s.jina_api_key = ""
    s.tavily_api_key = ""
    return s


def _csrf_headers(client: TestClient) -> dict[str, str]:
    token = client.cookies.get("aura_csrf") or ""
    return {"X-CSRF-Token": token}


def test_pre_migration_backup_legacy_ownership_and_zero_exposed_founder_info(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy_aura.db"
    con = sqlite3.connect(db_file)
    con.executescript(
        """
        CREATE TABLE conversations (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, default_agent TEXT NOT NULL DEFAULT 'auto',
            model TEXT NOT NULL, is_pinned INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO conversations VALUES ('legacy-c1', 'Founder Legacy Chat', 'auto', 'openai/gpt-oss-120b', 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        CREATE TABLE documents (
            id TEXT PRIMARY KEY, conversation_id TEXT, filename TEXT NOT NULL, mime_type TEXT NOT NULL,
            size_bytes INTEGER NOT NULL, storage_path TEXT NOT NULL, extracted_text TEXT NOT NULL, char_count INTEGER NOT NULL, created_at TEXT NOT NULL
        );
        INSERT INTO documents VALUES ('legacy-d1', 'legacy-c1', 'legacy.txt', 'text/plain', 12, 'x', 'hello legacy', 12, '2026-01-01T00:00:00Z');
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
            csrf_token_hash TEXT NOT NULL, is_admin_session INTEGER NOT NULL DEFAULT 0,
            ip_address TEXT NOT NULL DEFAULT '', user_agent TEXT NOT NULL DEFAULT '',
            expires_at TEXT NOT NULL, revoked_at TEXT, last_seen_at TEXT NOT NULL, created_at TEXT NOT NULL
        );
        """
    )
    con.commit()
    con.close()

    settings = _build_stage11_settings(tmp_path, DATABASE_PATH=str(db_file))
    app = create_app(settings=settings)
    with TestClient(app) as client:
        backups = list((tmp_path / "backups").glob("legacy_aura_pre_stage11_*.db"))
        assert len(backups) == 1

        # Public providers-status must NOT leak founder email, name, or admin metadata
        status = client.get("/api/auth/providers-status").json()
        dumped = json.dumps(status).lower()
        assert status["product_name"] == "AURA AI"
        assert "purush361" not in dumped
        assert "purushotham" not in dumped
        assert "founder_email" not in status
        assert status["google_oauth_configured"] is False
        assert status["email_configured"] is False
        assert status["sms_configured"] is False

        # Verify Founder DB provisioning in SQLite directly (SUPER_ADMIN + mobile +919741025568 + zero hardcoded pw)
        probe = sqlite3.connect(db_file)
        probe.row_factory = sqlite3.Row
        founder = probe.execute("SELECT * FROM users WHERE LOWER(email) = 'purush361@gmail.com'").fetchone()
        conv = probe.execute("SELECT user_id FROM conversations WHERE id = 'legacy-c1'").fetchone()
        probe.close()
        assert founder is not None
        assert founder["role"] == "SUPER_ADMIN"
        assert founder["phone_number"] == "+919741025568"
        assert founder["password_hash"] is None
        assert conv["user_id"] == founder["id"]

        # Public registration cannot claim reserved founder email
        reg = client.post(
            "/api/auth/register/email",
            json={
                "full_name": "Impostor",
                "email": "purush361@gmail.com",
                "password": "Password123",
                "confirm_password": "Password123",
            },
        )
        assert reg.status_code == 409
        assert reg.json()["error"]["code"] == "RESERVED_FOUNDER_EMAIL"

        # Unified login without provisioned founder password rejects uniformly as 401
        login_attempt = client.post(
            "/api/auth/login/email",
            json={"email": "purush361@gmail.com", "password": "admin"},
        )
        assert login_attempt.status_code == 401


def test_unauthenticated_api_access_blocked_and_csrf_enforced(tmp_path: Path) -> None:
    settings = _build_stage11_settings(tmp_path, RESEND_API_KEY="re_test_key")
    app = create_app(settings=settings)
    with TestClient(app) as client:
        for method, path in (
            ("GET", "/api/auth/me"),
            ("GET", "/api/auth/sessions"),
            ("GET", "/api/conversations"),
            ("POST", "/api/conversations"),
            ("GET", "/api/documents"),
            ("GET", "/api/memories"),
            ("GET", "/api/preferences"),
            ("GET", "/api/productivity/items"),
            ("GET", "/api/research/history"),
            ("POST", "/api/chat"),
            ("GET", "/api/admin/overview"),
            ("GET", "/api/admin/users"),
            ("GET", "/api/admin/audit-logs"),
        ):
            res = client.request(method, path)
            assert res.status_code == 401, f"Expected 401 for unauthenticated {method} {path}, got {res.status_code}"

        with pytest.raises(WebSocketDisconnect) as ws_exc:
            with client.websocket_connect("/api/voice/ws/stt"):
                pass
        assert ws_exc.value.code == 1008

        assert client.post(
            "/api/auth/register/phone/request-otp",
            json={"full_name": "Mobile User", "phone_number": "9876543210"},
        ).status_code == 410
        assert client.get("/api/auth/google/start").status_code == 503


def test_email_registration_reset_link_refresh_rotation_and_replay_protection(tmp_path: Path) -> None:
    sent_emails: list[dict[str, Any]] = []

    def resend_handler(req: httpx.Request) -> httpx.Response:
        sent_emails.append(json.loads(req.content.decode("utf-8")))
        return httpx.Response(200, json={"id": "email_123"})

    settings = _build_stage11_settings(
        tmp_path,
        RESEND_API_KEY="re_test_valid",
        FRONTEND_ORIGIN="http://localhost:5173",
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        app.state.email_service = EmailDeliveryService(settings, transport=httpx.MockTransport(resend_handler))

        # 1. Privilege escalation attempt rejected
        esc = client.post(
            "/api/auth/register/email",
            json={
                "full_name": "Attacker",
                "email": "attacker@example.com",
                "password": "Password123",
                "confirm_password": "Password123",
                "role": "SUPER_ADMIN",
            },
        )
        assert esc.status_code == 422

        # 2. Register with all 5 fields (including 10-digit mobile normalized to E.164)
        reg = client.post(
            "/api/auth/register/email",
            json={
                "full_name": "Alice Doe",
                "email": "alice@example.com",
                "phone_number": "9876543211",
                "password": "Password123",
                "confirm_password": "Password123",
            },
        )
        assert reg.status_code == 201
        code = _extract_6digit_code(sent_emails[-1]["text"])

        # 3. Unverified login blocked
        unverified_login = client.post(
            "/api/auth/login/email",
            json={"email": "alice@example.com", "password": "Password123"},
        )
        assert unverified_login.status_code == 403

        # 4. Resend cooldown triggers 429
        assert client.post("/api/auth/verify-email/resend", json={"email": "alice@example.com"}).status_code == 429

        # 5. Verify email -> issues aura_session + aura_refresh + aura_csrf cookies
        good_verify = client.post(
            "/api/auth/verify-email",
            json={"email": "alice@example.com", "code": code},
        )
        assert good_verify.status_code == 200
        assert good_verify.json()["user"]["phone_number"] == "+919876543211"
        assert good_verify.json()["is_admin_session"] is False
        old_refresh_token = client.cookies.get("aura_refresh")
        assert client.cookies.get("aura_session")
        assert old_refresh_token

        # 6. CSRF check on mutating API
        assert client.post("/api/conversations", json={"title": "Blocked CSRF"}).status_code == 403
        assert client.post("/api/conversations", json={"title": "Alice Chat"}, headers=_csrf_headers(client)).status_code == 201

        # 7. Refresh token rotation rotates BOTH aura_session & aura_refresh
        refreshed = client.post("/api/auth/refresh")
        assert refreshed.status_code == 200
        new_refresh_token = client.cookies.get("aura_refresh")
        assert new_refresh_token and new_refresh_token != old_refresh_token

        # 8. Replay attempt with old rotated refresh token MUST revoke the session family (401)
        replay_client = TestClient(app)
        replay_client.cookies.set("aura_refresh", old_refresh_token)
        assert replay_client.post("/api/auth/refresh").status_code == 401
        # Even the previously valid active session is now revoked after replay detection!
        assert client.get("/api/auth/me").status_code == 401

        # 9. Lockout triggers on 5th wrong password (429 for 60s) + Forgot Password link resets password & revokes sessions
        for attempt_idx in range(4):
            resp = client.post(
                "/api/auth/login/email",
                json={"email": "alice@example.com", "password": "WrongPassword99"},
            )
            assert resp.status_code == 401
            assert resp.json()["error"]["details"]["remaining_attempts"] == 3 - attempt_idx
        blocked_wrong = client.post(
            "/api/auth/login/email",
            json={"email": "alice@example.com", "password": "WrongPassword99"},
        )
        assert blocked_wrong.status_code == 429
        assert blocked_wrong.json()["error"]["code"] == "LOGIN_TEMPORARILY_BLOCKED"
        blocked_valid = client.post(
            "/api/auth/login/email",
            json={"email": "alice@example.com", "password": "Password123"},
        )
        assert blocked_valid.status_code == 429

        fp = client.post("/api/auth/forgot-password", json={"email": "alice@example.com"})
        assert fp.status_code == 200
        reset_token = _extract_reset_token(sent_emails[-1]["text"])

        rp = client.post(
            "/api/auth/reset-password",
            json={
                "token": reset_token,
                "new_password": "NewPassword456",
                "confirm_password": "NewPassword456",
            },
        )
        assert rp.status_code == 200

        # Old reset token cannot be reused
        assert client.post(
            "/api/auth/reset-password",
            json={
                "token": reset_token,
                "new_password": "NewPassword789",
                "confirm_password": "NewPassword789",
            },
        ).status_code == 400

        login_ok = client.post(
            "/api/auth/login/email",
            json={"email": "alice@example.com", "password": "NewPassword456"},
        )
        assert login_ok.status_code == 200

        # 10. Manage sessions list + change password + logout revokes cookies/session
        sessions_list = client.get("/api/auth/sessions").json()
        assert len(sessions_list) == 1
        assert sessions_list[0]["is_current"] is True
        cp = client.post(
            "/api/auth/change-password",
            json={
                "current_password": "NewPassword456",
                "new_password": "ChangedPass99",
                "confirm_password": "ChangedPass99",
            },
            headers=_csrf_headers(client),
        )
        assert cp.status_code == 200
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/auth/me").status_code == 401


def test_mobile_otp_disabled_and_direct_email_registration_without_phone_verification(tmp_path: Path) -> None:
    """Mobile OTP verification is removed across auth while email/password & Google OAuth work cleanly."""
    settings = _build_stage11_settings(tmp_path, FOUNDER_ADMIN_PASSWORD="FounderStrongPass99!")
    app = create_app(settings=settings)
    with TestClient(app) as client:
        # 1. Legacy mobile OTP endpoints fail cleanly as 410 Gone
        for path, body in (
            ("/api/auth/register/phone/request-otp", {"full_name": "User", "phone_number": "9876543210"}),
            ("/api/auth/register/phone/verify", {"full_name": "User", "phone_number": "9876543210", "code": "123456"}),
            ("/api/auth/login/phone/request-otp", {"phone_number": "9741025568"}),
            ("/api/auth/login/phone/verify", {"phone_number": "9741025568", "code": "123456"}),
        ):
            r = client.post(path, json=body)
            assert r.status_code == 410
            assert r.json()["error"]["code"] == "MOBILE_OTP_REMOVED"

        # 2. Regular email + password registration succeeds without phone number or OTP
        reg = client.post(
            "/api/auth/register/email",
            json={
                "full_name": "NoPhone User",
                "email": "nophone@example.com",
                "password": "Password123",
                "confirm_password": "Password123",
            },
        )
        assert reg.status_code == 201
        reg_body = reg.json()
        assert reg_body["registered"] is True
        assert reg_body["verification_required"] is False
        assert reg_body["user"]["role"] == "USER"
        assert client.get("/api/auth/me").status_code == 200
        client.post("/api/auth/logout")

        # Email + password sign-in succeeds cleanly without mobile verification
        relogin = client.post(
            "/api/auth/login/email",
            json={"email": "nophone@example.com", "password": "Password123"},
        )
        assert relogin.status_code == 200
        assert relogin.json()["user"]["email"] == "nophone@example.com"
        client.post("/api/auth/logout")

        # 3. Founder login via unified email/password auto-recognizes SUPER_ADMIN
        verify_founder = client.post(
            "/api/auth/login/email",
            json={"email": "purush361@gmail.com", "password": "FounderStrongPass99!"},
        )
        assert verify_founder.status_code == 200
        assert verify_founder.json()["user"]["role"] == "SUPER_ADMIN"
        assert verify_founder.json()["is_admin_session"] is True
        assert client.get("/api/admin/overview").status_code == 200


def test_unified_google_oauth_and_automatic_founder_recognition(tmp_path: Path) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_numbers = private_key.public_key().public_numbers()
    jwk_entry = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": "google-test-kid-1",
        "n": _int_to_b64url(pub_numbers.n),
        "e": _int_to_b64url(pub_numbers.e),
    }

    settings = _build_stage11_settings(
        tmp_path,
        GOOGLE_CLIENT_ID="test-client-id.apps.googleusercontent.com",
        GOOGLE_CLIENT_SECRET="GOCSPX-test-secret",
        GOOGLE_REDIRECT_URI="http://localhost:5173/auth/callback",
    )

    next_claims_override: dict[str, Any] = {}

    def google_handler(req: httpx.Request) -> httpx.Response:
        if "oauth2.googleapis.com/token" in str(req.url):
            body_params = parse_qs(req.content.decode("utf-8"))
            if body_params.get("code", [""])[0] == "bad-code-value":
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Malformed auth code."})
            now = int(time.time())
            claims = {
                "iss": "https://accounts.google.com",
                "aud": "test-client-id.apps.googleusercontent.com",
                "sub": "google-sub-12345",
                "email": "purush361@gmail.com",
                "email_verified": True,
                "name": "S Purushotham",
                "picture": "https://lh3.googleusercontent.com/founder.png",
                "iat": now,
                "exp": now + 300,
                **next_claims_override,
            }
            id_tok = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "google-test-kid-1"})
            return httpx.Response(200, json={"access_token": "ya29.test", "id_token": id_tok})
        if "googleapis.com/oauth2/v3/certs" in str(req.url):
            return httpx.Response(200, json={"keys": [jwk_entry]})
        return httpx.Response(404)

    app = create_app(settings=settings)
    with TestClient(app) as client:
        app.state.google_oauth_service = GoogleOAuthService(settings, transport=httpx.MockTransport(google_handler))

        # 1. Invalid code fails closed without exposing client_secret
        start = client.get("/api/auth/google/start").json()
        q = parse_qs(urlparse(start["authorize_url"]).query)
        state, nonce = q["state"][0], q["nonce"][0]

        bad_code_res = client.post("/api/auth/google/callback", json={"code": "bad-code-value", "state": state})
        assert bad_code_res.status_code == 401
        assert bad_code_res.json()["error"]["code"] == "GOOGLE_TOKEN_EXCHANGE_FAILED"
        assert "invalid_grant" in bad_code_res.json()["error"]["message"]
        assert "GOCSPX" not in bad_code_res.text

        next_claims_override.clear()
        next_claims_override.update({"sub": "sub-u1", "email": "user1@gmail.com", "email_verified": True, "nonce": "wrong"})
        assert client.post("/api/auth/google/callback", json={"code": "auth-code-0", "state": state}).status_code == 401

        next_claims_override.clear()
        next_claims_override.update({"sub": "sub-u1", "email": "user1@gmail.com", "email_verified": False, "nonce": nonce})
        assert client.post("/api/auth/google/callback", json={"code": "auth-code-1", "state": state}).status_code == 401

        # 2. Normal user Google login gets USER role and HTTP 403 on admin routes
        start_norm = client.get("/api/auth/google/start").json()
        q_norm = parse_qs(urlparse(start_norm["authorize_url"]).query)
        next_claims_override.clear()
        next_claims_override.update({"sub": "sub-norm", "email": "normal@gmail.com", "email_verified": True, "nonce": q_norm["nonce"][0]})
        res_norm = client.post("/api/auth/google/callback", json={"code": "auth-code-2", "state": q_norm["state"][0]})
        assert res_norm.status_code == 200
        assert res_norm.json()["user"]["role"] == "USER"
        assert res_norm.json()["is_admin_session"] is False
        assert client.get("/api/admin/overview").status_code == 403

        # 3. Founder signs in via SAME unified Google flow -> automatically recognized as SUPER_ADMIN
        client_f = TestClient(app)
        start_f = client_f.get("/api/auth/google/start").json()
        q_f = parse_qs(urlparse(start_f["authorize_url"]).query)
        next_claims_override.clear()
        next_claims_override.update({"sub": "sub-founder", "email": "purush361@gmail.com", "email_verified": True, "nonce": q_f["nonce"][0]})
        res_f = client_f.post("/api/auth/google/callback", json={"code": "auth-code-3", "state": q_f["state"][0]})
        assert res_f.status_code == 200
        data = res_f.json()
        assert data["user"]["role"] == "SUPER_ADMIN"
        assert data["user"]["avatar_url"] == "https://lh3.googleusercontent.com/founder.png"
        assert data["is_admin_session"] is True
        assert data["redirect_to"] == "/dashboard"
        assert client_f.cookies.get("aura_session")
        assert client_f.cookies.get("aura_refresh")
        # Immediate access to BOTH workspaces with no second login, then clean logout revocation
        assert client_f.get("/api/conversations").status_code == 200
        assert client_f.get("/api/admin/overview").status_code == 200
        assert client_f.post("/api/auth/logout").status_code == 200
        assert client_f.get("/api/auth/me").status_code == 401


def test_unified_founder_email_login_workspace_switching_rbac_and_isolation(tmp_path: Path) -> None:
    sent_emails: list[dict[str, Any]] = []
    settings = _build_stage11_settings(
        tmp_path,
        RESEND_API_KEY="re_test_admin",
        FOUNDER_ADMIN_PASSWORD="FounderStrongPass99!",
    )
    app = create_app(settings=settings)

    with TestClient(app) as founder_client:
        app.state.email_service = EmailDeliveryService(
            settings,
            transport=httpx.MockTransport(
                lambda req: (sent_emails.append(json.loads(req.content.decode("utf-8"))), httpx.Response(200, json={"id": "1"}))[1]
            ),
        )

        # Register User A & User B separately
        client_a = TestClient(app)
        client_b = TestClient(app)
        for c, name, em in ((client_a, "User One", "one@example.com"), (client_b, "User Two", "two@example.com")):
            r = c.post(
                "/api/auth/register/email",
                json={"full_name": name, "email": em, "password": "Password123", "confirm_password": "Password123"},
            )
            assert r.status_code == 201
            code = _extract_6digit_code(sent_emails[-1]["text"])
            assert c.post("/api/auth/verify-email", json={"email": em, "code": code}).status_code == 200

        # User A creates private data
        conv_a = client_a.post(
            "/api/conversations",
            json={"title": "Top Secret Project Alpha"},
            headers=_csrf_headers(client_a),
        ).json()
        doc_a = client_a.post(
            "/api/documents/upload",
            files={"file": ("secret.txt", b"Secret financial figures 99123.", "text/plain")},
            headers=_csrf_headers(client_a),
        ).json()
        mem_a = client_a.post(
            "/api/memories",
            json={"category": "Projects", "content": "Building secret stealth startup.", "importance": 4},
            headers=_csrf_headers(client_a),
        ).json()
        task_a = client_a.post(
            "/api/productivity/items",
            json={"title": "Private Patent Filing"},
            headers=_csrf_headers(client_a),
        ).json()

        # User B isolated from User A
        assert client_b.get("/api/conversations").json() == []
        assert client_b.get("/api/documents").json() == []
        assert client_b.get("/api/memories").json() == []
        assert client_b.get("/api/productivity/items").json() == []
        assert client_b.get(f"/api/conversations/{conv_a['id']}").status_code == 404
        assert client_b.get(f"/api/documents/{doc_a['id']}").status_code == 404
        assert client_b.patch(f"/api/memories/{mem_a['id']}", json={"content": "Tamper"}, headers=_csrf_headers(client_b)).status_code == 404
        assert client_b.delete(f"/api/productivity/items/{task_a['id']}", headers=_csrf_headers(client_b)).status_code == 404

        # Normal user blocked from admin API (403)
        assert client_a.get("/api/admin/overview").status_code == 403

        # Founder logs in ONCE via unified /api/auth/login/email -> accesses BOTH workspaces seamlessly
        founder_login = founder_client.post(
            "/api/auth/login/email",
            json={"email": "purush361@gmail.com", "password": "FounderStrongPass99!"},
        )
        assert founder_login.status_code == 200
        assert founder_login.json()["user"]["role"] == "SUPER_ADMIN"
        assert founder_login.json()["is_admin_session"] is True

        # Switch to User Workspace + Admin Dashboard with ZERO second login
        assert founder_client.get("/api/conversations").status_code == 200
        ov = founder_client.get("/api/admin/overview").json()
        assert ov["overview"]["total_users"] >= 3
        users_list = founder_client.get("/api/admin/users").json()
        dumped_users = json.dumps(users_list)
        assert "password_hash" not in dumped_users
        assert "Top Secret Project Alpha" not in dumped_users

        # Suspend User A + audited support inspect
        user_a_id = next(u["id"] for u in users_list if u["email"] == "one@example.com")
        assert founder_client.patch(
            f"/api/admin/users/{user_a_id}/status",
            json={"status": "suspended", "reason": "Automated policy check"},
            headers=_csrf_headers(founder_client),
        ).status_code == 200
        assert client_a.get("/api/conversations").status_code in (401, 403)

        insp = founder_client.post(
            f"/api/admin/support/inspect-conversation/{conv_a['id']}",
            json={"ticket_reason": "Support Ticket #4401 requested troubleshooting"},
            headers=_csrf_headers(founder_client),
        )
        assert insp.status_code == 200

        logs = founder_client.get("/api/admin/audit-logs").json()
        actions = [l["action"] for l in logs]
        assert "ADMIN_SESSION_STARTED" in actions
        assert "USER_SUSPENDED" in actions
        assert "SUPPORT_CONVERSATION_INSPECTED" in actions
        assert "UNAUTHORIZED_ADMIN_ATTEMPT" in actions

        # Safe admin config exposes zero API keys or passwords
        safe_cfg = founder_client.get("/api/admin/settings").json()
        assert "groq_api_key" not in json.dumps(safe_cfg)
        assert "FounderStrongPass" not in json.dumps(safe_cfg)
