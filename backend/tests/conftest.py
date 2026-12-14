"""Shared pytest fixtures for isolated FastAPI + SQLite testing."""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.groq_client import StreamToken
from app.services.security import generate_opaque_token, hash_password, hash_token


def authenticate_test_client(
    client: TestClient,
    app,
    *,
    email: str = "testuser@aura.local",
    full_name: str = "Test Workspace User",
    role: str = "USER",
    is_admin_session: bool = False,
) -> dict:
    """Create a real verified user + session cookie + CSRF header on a TestClient."""
    now = datetime.now(timezone.utc)
    now_str = now.isoformat()
    exp_str = (now + timedelta(days=2)).isoformat()
    norm_email = email.strip().lower()
    raw_sess = generate_opaque_token(32)
    raw_refresh = generate_opaque_token(32)
    raw_csrf = generate_opaque_token(24)

    con = sqlite3.connect(app.state.db.db_path)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute("SELECT * FROM users WHERE LOWER(email) = ?", (norm_email,)).fetchone()
        if row is None:
            user_id = str(uuid.uuid4())
            pw_hash = hash_password("TestPass123")
            con.execute(
                """
                INSERT INTO users (
                    id, full_name, email, phone_number, password_hash, role, status,
                    email_verified, phone_verified, is_founder, created_at, updated_at
                )
                VALUES (?, ?, ?, NULL, ?, ?, 'active', 1, 0, ?, ?, ?)
                """,
                (user_id, full_name, norm_email, pw_hash, role, 1 if role == "SUPER_ADMIN" else 0, now_str, now_str),
            )
            con.execute(
                """
                INSERT INTO auth_identities (id, user_id, provider, provider_subject, verified, metadata_json, created_at, updated_at)
                VALUES (?, ?, 'email', ?, 1, '{}', ?, ?)
                """,
                (str(uuid.uuid4()), user_id, norm_email, now_str, now_str),
            )
            user = {"id": user_id, "email": norm_email, "full_name": full_name, "role": role}
        else:
            user_id = row["id"]
            if role in ("ADMIN", "SUPER_ADMIN") and row["role"] != role:
                con.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
            user = {"id": user_id, "email": norm_email, "full_name": row["full_name"], "role": role}

        con.execute(
            """
            INSERT INTO sessions (
                id, user_id, token_hash, refresh_token_hash, csrf_token_hash, is_admin_session,
                ip_address, user_agent, expires_at, refresh_expires_at, last_seen_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, '127.0.0.1', 'pytest', ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                user_id,
                hash_token(raw_sess),
                hash_token(raw_refresh),
                hash_token(raw_csrf),
                1 if (is_admin_session or role in ("ADMIN", "SUPER_ADMIN")) else 0,
                exp_str,
                exp_str,
                now_str,
                now_str,
            ),
        )
        con.commit()
    finally:
        con.close()

    client.cookies.set("aura_session", raw_sess)
    client.cookies.set("aura_refresh", raw_refresh)
    client.cookies.set("aura_csrf", raw_csrf)
    client.headers.update({"X-CSRF-Token": raw_csrf})
    return user


class FakeGroqService:
    """Deterministic async mock replacing live Groq calls in unit tests."""

    def __init__(self, *, configured: bool = True) -> None:
        self.is_configured = configured
        self.calls: list[dict] = []

    async def close(self) -> None:
        return None

    async def list_models(self, *, force_refresh: bool = False) -> list[dict[str, str]]:
        return [
            {
                "id": "openai/gpt-oss-120b",
                "label": "GPT-OSS 120B",
                "owned_by": "OpenAI",
                "tier": "reasoning",
            }
        ]

    async def complete_json(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 300,
    ) -> str:
        user_text = messages[-1]["content"].lower()
        if "extract concrete tasks" in messages[0]["content"].lower():
            return (
                '{"items": [{"kind": "task", "title": "Ship AURA AI milestone", '
                '"details": "Extracted from assistant plan", "priority": "high", "due_at": null}]}'
            )
        if "python" in user_text or "code" in user_text or "bug" in user_text:
            return '{"agent_id": "coding", "collaborate_with": null, "reason": "Coding request detected"}'
        if "compare" in user_text or "research" in user_text:
            return '{"agent_id": "research", "collaborate_with": null, "reason": "Research synthesis needed"}'
        if "task" in user_text or "remind" in user_text or "schedule" in user_text:
            return '{"agent_id": "productivity", "collaborate_with": null, "reason": "Productivity planning request"}'
        return '{"agent_id": "conversational", "collaborate_with": null, "reason": "General dialogue"}'

    async def complete_text(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 450,
    ) -> str:
        self.calls.append({"messages": messages, "model": model, "kind": "complete_text"})
        return "Concise summary preserving key facts and decisions."

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.6,
        max_tokens: int = 4096,
    ) -> AsyncIterator[StreamToken]:
        self.calls.append({"messages": messages, "model": model})
        yield StreamToken(delta="Hello ")
        yield StreamToken(delta="from AURA AI.")
        yield StreamToken(delta="", prompt_tokens=42, completion_tokens=6, is_final=True)


@pytest.fixture()
def test_client(tmp_path: Path):
    settings = Settings(
        GROQ_API_KEY="",
        DATABASE_PATH=str(tmp_path / "test_aura.db"),
        UPLOAD_DIR=str(tmp_path / "uploads"),
    )
    # Keep unit-test fixture strictly isolated from external .env API keys
    settings.groq_api_key = ""
    settings.sarvam_api_key = ""
    settings.pollinations_api_key = ""
    settings.jina_api_key = ""
    settings.tavily_api_key = ""
    app = create_app(settings=settings)
    with TestClient(app) as client:
        fake_groq = FakeGroqService(configured=True)
        app.state.groq = fake_groq
        app.state.orchestrator.groq = fake_groq
        authenticate_test_client(client, app)
        yield client, app, fake_groq


@pytest.fixture()
def anon_test_client(tmp_path: Path):
    settings = Settings(
        GROQ_API_KEY="",
        DATABASE_PATH=str(tmp_path / "anon_aura.db"),
        UPLOAD_DIR=str(tmp_path / "anon_uploads"),
    )
    settings.groq_api_key = ""
    settings.sarvam_api_key = ""
    settings.pollinations_api_key = ""
    settings.jina_api_key = ""
    settings.tavily_api_key = ""
    app = create_app(settings=settings)
    with TestClient(app) as client:
        fake_groq = FakeGroqService(configured=True)
        app.state.groq = fake_groq
        app.state.orchestrator.groq = fake_groq
        yield client, app, fake_groq
