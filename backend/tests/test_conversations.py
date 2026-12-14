"""Tests for SQLite conversation CRUD and message persistence."""

from __future__ import annotations


def test_conversation_crud_lifecycle(test_client) -> None:
    client, _app, _fake = test_client

    create_res = client.post(
        "/api/conversations",
        json={"title": "Architecture Review", "default_agent": "coding"},
    )
    assert create_res.status_code == 201
    conv = create_res.json()
    conv_id = conv["id"]
    assert conv["title"] == "Architecture Review"
    assert conv["default_agent"] == "coding"
    assert conv["is_pinned"] is False

    list_res = client.get("/api/conversations")
    assert list_res.status_code == 200
    assert any(c["id"] == conv_id for c in list_res.json())

    patch_res = client.patch(
        f"/api/conversations/{conv_id}",
        json={"title": "Updated Title", "is_pinned": True},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["title"] == "Updated Title"
    assert patch_res.json()["is_pinned"] is True

    detail_res = client.get(f"/api/conversations/{conv_id}")
    assert detail_res.status_code == 200
    assert detail_res.json()["messages"] == []

    del_res = client.delete(f"/api/conversations/{conv_id}")
    assert del_res.status_code == 204

    missing_res = client.get(f"/api/conversations/{conv_id}")
    assert missing_res.status_code == 404
