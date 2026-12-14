"""Tests for multi-agent routing, SSE streaming, and productivity artifact capture."""

from __future__ import annotations

import json


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_json = "{}"
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_json = line.split(":", 1)[1].strip()
        events.append((event_name, json.loads(data_json)))
    return events


def test_sse_auto_routing_and_persistence(test_client) -> None:
    client, _app, _fake = test_client

    res = client.post(
        "/api/chat/stream",
        json={"message": "Debug this Python FastAPI async bug", "agent_id": "auto"},
    )
    assert res.status_code == 200
    events = _parse_sse(res.text)
    names = [e[0] for e in events]
    assert "routing" in names
    assert "token" in names
    assert "done" in names

    routing = next(d for name, d in events if name == "routing")
    assert routing["agent_id"] == "coding"
    assert routing["mode"] == "auto"

    done = next(d for name, d in events if name == "done")
    conv_id = done["conversation_id"]
    assert done["message"]["content"] == "Hello from AURA AI."

    msgs = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[1]["role"] == "assistant"
    assert msgs[1]["agent_id"] == "coding"


def test_mention_routing_and_productivity_capture(test_client) -> None:
    client, _app, _fake = test_client

    res = client.post(
        "/api/chat/stream",
        json={
            "message": "@tasks Create a high priority task to ship AURA AI milestone",
            "agent_id": "auto",
        },
    )
    assert res.status_code == 200
    events = _parse_sse(res.text)

    routing = next(d for name, d in events if name == "routing")
    assert routing["agent_id"] == "productivity"
    assert routing["mode"] == "mention"

    artifact = next(d for name, d in events if name == "artifact")
    assert artifact["kind"] == "productivity_items"
    assert artifact["items"][0]["title"] == "Ship AURA AI milestone"

    items = client.get("/api/productivity/items").json()
    assert len(items) == 1
    assert items[0]["priority"] == "high"


def test_collaborative_document_handoff_and_error_stream(test_client) -> None:
    client, app, fake_groq = test_client

    upload = client.post(
        "/api/documents/upload",
        files={"file": ("sprint.md", b"- Fix login bug\n- Add dark mode", "text/markdown")},
    )
    doc_id = upload.json()["id"]

    res = client.post(
        "/api/chat/stream",
        json={
            "message": "Turn this document into prioritized tasks and add them",
            "document_ids": [doc_id],
        },
    )
    assert res.status_code == 200
    events = _parse_sse(res.text)
    routing = next(d for name, d in events if name == "routing")
    assert routing["agent_id"] == "productivity"
    assert routing["collaborator_id"] == "document"
    assert routing["mode"] == "collaborative"
    assert any(name == "status" and d.get("stage") == "collaborating" for name, d in events)

    # Verify graceful SSE error event when Groq is unconfigured
    fake_groq.is_configured = False
    async def _unconfigured_stream(**_kwargs):
        from app.core.exceptions import GroqNotConfiguredError
        raise GroqNotConfiguredError()
        yield  # pragma: no cover

    fake_groq.stream_chat = _unconfigured_stream  # type: ignore[method-assign]
    err_res = client.post("/api/chat/stream", json={"message": "Hello"})
    assert err_res.status_code == 200
    err_events = _parse_sse(err_res.text)
    err = next(d for name, d in err_events if name == "error")
    assert err["code"] == "GROQ_NOT_CONFIGURED"


def test_sync_chat_completion_endpoint(test_client) -> None:
    client, _app, _fake = test_client
    res = client.post(
        "/api/chat",
        json={"message": "Explain recursion clearly", "agent_id": "conversational"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["message"]["content"] == "Hello from AURA AI."
    assert body["routing"]["agent_id"] == "conversational"
    assert body["conversation_id"]
