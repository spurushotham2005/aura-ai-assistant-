"""Tests for health, agents, models, and secret safety."""

from __future__ import annotations

from app.core.config import Settings
from app.core.exceptions import sanitize_error_message


def test_groq_model_env_override() -> None:
    settings = Settings(GROQ_API_KEY="", GROQ_MODEL="qwen/qwen3.8-27b")
    assert settings.default_groq_model == "qwen/qwen3.8-27b"


def test_health_and_agents_catalog(test_client) -> None:
    client, _app, _fake = test_client

    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["tagline"] == "Intelligence Beyond Imagination."
    assert body["database"] == "connected"
    assert "groq_api_key" not in body

    agents_res = client.get("/api/agents")
    assert agents_res.status_code == 200
    agent_ids = {a["id"] for a in agents_res.json()}
    assert agent_ids == {"conversational", "research", "document", "coding", "productivity"}

    models_res = client.get("/api/models")
    assert models_res.status_code == 200
    assert len(models_res.json()) >= 1


def test_secret_sanitization() -> None:
    leaked = "Error with gsk_abcdefghijklmnopqrstuvwxyz123456 and Bearer secret_token_123456"
    cleaned = sanitize_error_message(leaked)
    assert "gsk_" not in cleaned
    assert "secret_token_123456" not in cleaned
    assert "[REDACTED]" in cleaned
