"""Stage 4 tests covering each of the 5 agents, auto-routing, context, calculations, and logging."""

from __future__ import annotations

import logging

from app.agents.productivity import extract_verified_calculations, safe_calculate
from app.core.logging_config import SecretRedactingFilter


def test_productivity_safe_calculator() -> None:
    assert safe_calculate("15 * 4 + 10") == "70"
    assert safe_calculate("(1200 * 1.18) / 12") == "118"
    assert safe_calculate("sqrt(144)") == "12"
    # Reject arbitrary code execution attempts
    assert safe_calculate("__import__('os').system('echo hi')") is None

    calcs = extract_verified_calculations("Calculate 18% of 500 and also 24 * 7")
    assert any("18% of 500 = 90" in c for c in calcs)
    assert any("24 * 7 = 168" in c for c in calcs)


def test_secret_redacting_log_filter() -> None:
    flt = SecretRedactingFilter()
    record = logging.LogRecord(
        name="aura.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Failed using key gsk_supersecretkey1234567890",
        args=(),
        exc_info=None,
    )
    assert flt.filter(record) is True
    assert "gsk_" not in record.msg
    assert "[REDACTED]" in record.msg


def test_each_agent_independently(test_client) -> None:
    client, _app, fake_groq = test_client

    # Upload a sample document so Document Agent has content to cite
    doc_res = client.post(
        "/api/documents/upload",
        files={"file": ("specs.txt", b"AURA uses SQLite for memory and FastAPI for SSE.", "text/plain")},
    )
    doc_id = doc_res.json()["id"]

    cases = [
        ("conversational", "Explain what an API gateway is clearly.", []),
        ("research", "Compare SQLite vs PostgreSQL pros and cons.", []),
        ("coding", "Write a Python function to reverse a linked list step by step.", []),
        ("document", "Summarize the uploaded specification.", [doc_id]),
        ("productivity", "Calculate 20% of 1500 and organize my afternoon schedule.", []),
    ]

    for agent_id, prompt, doc_ids in cases:
        res = client.post(
            "/api/chat",
            json={"message": prompt, "agent_id": agent_id, "document_ids": doc_ids},
        )
        assert res.status_code == 200, f"Failed for {agent_id}: {res.text}"
        body = res.json()
        assert body["routing"]["agent_id"] == agent_id
        assert body["routing"]["mode"] == "manual"
        assert body["message"]["agent_id"] == agent_id

        system_prompt = fake_groq.calls[-1]["messages"][0]["content"]
        if agent_id == "document":
            assert "AURA uses SQLite" in system_prompt
        if agent_id == "productivity":
            assert "20% of 1500 = 300" in system_prompt


def test_aura_core_auto_routing_and_conversation_context(test_client) -> None:
    client, _app, fake_groq = test_client

    # Auto-route to coding
    r1 = client.post(
        "/api/chat",
        json={"message": "Debug this Python FastAPI error", "agent_id": "auto"},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["routing"]["agent_id"] == "coding"
    assert d1["routing"]["mode"] == "auto"
    conv_id = d1["conversation_id"]

    # Follow-up in same conversation auto-routes to research while keeping Turn 1 history
    r2 = client.post(
        "/api/chat",
        json={
            "conversation_id": conv_id,
            "message": "Now compare FastAPI vs Flask advantages and disadvantages",
            "agent_id": "auto",
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["routing"]["agent_id"] == "research"

    last_messages = fake_groq.calls[-1]["messages"]
    assert any("Debug this Python FastAPI error" in m["content"] for m in last_messages)
    assert any("Hello from AURA AI." in m["content"] for m in last_messages)

    # Auto-route to productivity
    r3 = client.post(
        "/api/chat",
        json={"message": "Create a task list and schedule for tomorrow", "agent_id": "auto"},
    )
    assert r3.status_code == 200
    assert r3.json()["routing"]["agent_id"] == "productivity"

    # Auto-route to conversational
    r4 = client.post(
        "/api/chat",
        json={"message": "Tell me an inspiring thought about space exploration", "agent_id": "auto"},
    )
    assert r4.status_code == 200
    assert r4.json()["routing"]["agent_id"] == "conversational"
