"""Group C tests: single-use Voice WebSocket ticket auth, replay rejection, Sarvam setup notice, and voice catalog."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any

import jwt
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import Settings
from app.main import create_app
from app.services.security import sign_voice_ws_ticket


def _settings(tmp: str, *, sarvam_key: str = "fake-sarvam-key") -> Settings:
    return Settings(
        APP_ENV="development",
        DATABASE_URL="",
        DATABASE_PATH=str(Path(tmp) / "voice.db"),
        UPLOAD_DIR=str(Path(tmp) / "uploads"),
        GROQ_API_KEY="fake-groq-key",
        SARVAM_API_KEY=sarvam_key,
        REQUIRE_EMAIL_VERIFICATION=False,
        AUTH_SECRET_KEY="test-group-c-voice-secret-at-least-32-bytes",
        FOUNDER_ADMIN_EMAIL="founder@example.com",
        FOUNDER_NAME="Founder",
        FOUNDER_ADMIN_PASSWORD="FounderPassword!123",
    )


def _register_and_get_csrf(client: TestClient, email: str = "vuser@example.com") -> tuple[str, str]:
    reg = client.post(
        "/api/auth/register/email",
        json={
            "full_name": "Voice User",
            "email": email,
            "password": "StrongPassword!1",
            "confirm_password": "StrongPassword!1",
        },
    )
    assert reg.status_code == 201, reg.text
    body = reg.json()
    return body["user"]["id"], body["csrf_token"]


class _FakeUpstreamWs:
    """Minimal async WS stub to verify authenticated proxy handshake without hitting Sarvam servers."""

    def __init__(self, messages: list[str] | None = None) -> None:
        self._messages = list(messages or [])

    async def __aenter__(self) -> "_FakeUpstreamWs":
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False

    async def send(self, _data: str) -> None:
        return None

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        if self._messages:
            return self._messages.pop(0)
        raise StopAsyncIteration


def test_voice_ws_ticket_missing_sarvam_key_and_unauth():
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(_settings(tmp, sarvam_key=""))
        with TestClient(app) as client:
            # Unauthenticated ticket request blocked
            assert client.post("/api/voice/ws-ticket", json={"purpose": "stt"}).status_code == 401

            # Authenticated but SARVAM_API_KEY missing -> clear 503 setup error (never leaks secrets)
            _uid, csrf = _register_and_get_csrf(client)
            res = client.post(
                "/api/voice/ws-ticket",
                json={"purpose": "stt"},
                headers={"X-CSRF-Token": csrf},
            )
            assert res.status_code == 503
            body = res.json()
            assert body["error"]["code"] == "SARVAM_NOT_CONFIGURED"
            assert "SARVAM_API_KEY" in body["error"]["message"]

            caps = client.get("/api/voice/capabilities")
            assert caps.status_code == 200
            assert caps.json()["sarvam_configured"] is False
            speakers = caps.json()["speakers"]
            # English, Hindi, Telugu voices with gender metadata
            langs = {s["language"] for s in speakers}
            assert {"en-IN", "hi-IN", "te-IN"}.issubset(langs)
            genders = {s.get("gender") for s in speakers}
            assert {"male", "female"}.issubset(genders)


def test_voice_ws_ticket_single_use_expiry_purpose_and_cookie_fallback(monkeypatch):
    from app.routers import voice as voice_router

    monkeypatch.setattr(voice_router.websockets, "connect", lambda *a, **kw: _FakeUpstreamWs())

    with tempfile.TemporaryDirectory() as tmp:
        settings = _settings(tmp, sarvam_key="fake-sarvam-key")
        app = create_app(settings)
        with TestClient(app) as client:
            uid, csrf = _register_and_get_csrf(client)

            # 1. Mint valid 30s single-use STT ticket
            t_res = client.post(
                "/api/voice/ws-ticket",
                json={"purpose": "stt"},
                headers={"X-CSRF-Token": csrf},
            )
            assert t_res.status_code == 200, t_res.text
            ticket_data = t_res.json()
            stt_ticket = ticket_data["ticket"]
            assert ticket_data["purpose"] == "stt"
            assert ticket_data["expires_in"] == 30
            assert ticket_data["sarvam_configured"] is True

            # Verify first use succeeds WITHOUT session cookies (simulates blocked third-party cookies!)
            # Create a fresh TestClient without re-entering app lifespan so the shared DB stays open.
            anon_client = TestClient(app)
            with anon_client.websocket_connect(f"/api/voice/ws/stt?ticket={stt_ticket}") as ws:
                ready = json.loads(ws.receive_text())
                assert ready["type"] == "ready"

            # 2. Replay of exact same ticket MUST be rejected with 1008
            try:
                with anon_client.websocket_connect(f"/api/voice/ws/stt?ticket={stt_ticket}") as ws:
                    ws.receive_text()
                    assert False, "Replayed WebSocket ticket should have been rejected"
            except WebSocketDisconnect as exc:
                assert exc.code == 1008

            # 3. Wrong-purpose ticket (STT ticket used on /ws/tts) MUST be rejected with 1008
            t_stt2 = client.post(
                "/api/voice/ws-ticket",
                json={"purpose": "stt"},
                headers={"X-CSRF-Token": csrf},
            ).json()["ticket"]
            try:
                with anon_client.websocket_connect(f"/api/voice/ws/tts?ticket={t_stt2}") as ws:
                    ws.receive_text()
                    assert False, "Wrong-purpose WebSocket ticket should have been rejected"
            except WebSocketDisconnect as exc:
                assert exc.code == 1008

            # 4. Expired ticket MUST be rejected with 1008
            expired_ticket = jwt.encode(
                {
                    "typ": "aura_voice_ws_ticket",
                    "sub": uid,
                    "purpose": "stt",
                    "jti": "expired-jti-001",
                    "iat": int(time.time()) - 120,
                    "exp": int(time.time()) - 60,
                },
                settings.auth_secret_key,
                algorithm="HS256",
            )
            try:
                with anon_client.websocket_connect(f"/api/voice/ws/stt?ticket={expired_ticket}") as ws:
                    ws.receive_text()
                    assert False, "Expired WebSocket ticket should have been rejected"
            except WebSocketDisconnect as exc:
                assert exc.code == 1008

            # 5. Valid TTS ticket works on /ws/tts without cookies
            tts_ticket = client.post(
                "/api/voice/ws-ticket",
                json={"purpose": "tts"},
                headers={"X-CSRF-Token": csrf},
            ).json()["ticket"]
            with anon_client.websocket_connect(f"/api/voice/ws/tts?ticket={tts_ticket}") as ws:
                ws.send_text(
                    json.dumps(
                        {
                            "type": "config",
                            "data": {
                                "language_code": "te-IN",
                                "speaker": "auto",
                                "auto_detect_language": False,
                            },
                        }
                    )
                )
                resolved = json.loads(ws.receive_text())
                assert resolved["type"] == "config_resolved"
                assert resolved["data"]["language_code"] == "te-IN"

            # 6. Completely unauthenticated WS without ticket or cookie rejected with 1008
            try:
                with anon_client.websocket_connect("/api/voice/ws/stt") as ws:
                    ws.receive_text()
                    assert False, "Unauthenticated WS should have been rejected"
            except WebSocketDisconnect as exc:
                assert exc.code == 1008

            # 7. Invalid explicit ticket MUST NOT silently fall back to session cookie
            try:
                with client.websocket_connect("/api/voice/ws/stt?ticket=tampered.invalid.token") as ws:
                    ws.receive_text()
                    assert False, "Invalid ticket must not fall back to session cookie"
            except WebSocketDisconnect as exc:
                assert exc.code == 1008

            # 8. Omitting ?ticket= still allows first-party cookie fallback
            with client.websocket_connect("/api/voice/ws/stt") as ws:
                ready = json.loads(ws.receive_text())
                assert ready["type"] == "ready"
