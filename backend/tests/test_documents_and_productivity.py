"""Tests for document upload, validation, extraction, and productivity CRUD."""

from __future__ import annotations


def test_document_upload_and_validation(test_client) -> None:
    client, _app, fake_groq = test_client

    # Reject unsupported file type
    bad = client.post(
        "/api/documents/upload",
        files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
    )
    assert bad.status_code == 400

    # Accept markdown file
    good = client.post(
        "/api/documents/upload",
        files={"file": ("notes.md", b"# Q4 Plan\nLaunch AURA AI cleanly.", "text/markdown")},
    )
    assert good.status_code == 201
    doc = good.json()
    doc_id = doc["id"]
    assert doc["filename"] == "notes.md"
    assert doc["char_count"] > 10

    detail = client.get(f"/api/documents/{doc_id}")
    assert detail.status_code == 200
    assert "Launch AURA AI cleanly" in detail.json()["preview_text"]

    # Querying with attached document routes to document agent and injects text
    chat_res = client.post(
        "/api/chat/stream",
        json={"message": "Summarize this file", "document_ids": [doc_id]},
    )
    assert chat_res.status_code == 200
    assert "event: routing" in chat_res.text
    assert '"agent_id": "document"' in chat_res.text
    assert "Launch AURA AI cleanly" in fake_groq.calls[-1]["messages"][0]["content"]

    del_res = client.delete(f"/api/documents/{doc_id}")
    assert del_res.status_code == 204


def test_productivity_crud(test_client) -> None:
    client, _app, _fake = test_client

    created = client.post(
        "/api/productivity/items",
        json={"title": "Draft presentation", "kind": "task", "priority": "high"},
    )
    assert created.status_code == 201
    item_id = created.json()["id"]

    updated = client.patch(
        f"/api/productivity/items/{item_id}",
        json={"status": "done"},
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "done"

    listed = client.get("/api/productivity/items?status=done").json()
    assert len(listed) == 1

    deleted = client.delete(f"/api/productivity/items/{item_id}")
    assert deleted.status_code == 204
