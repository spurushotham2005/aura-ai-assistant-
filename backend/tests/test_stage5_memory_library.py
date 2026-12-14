"""Stage 5 tests: long-term memory, personalization, DOCX/PDF/TXT library, multi-doc RAG, and search."""

from __future__ import annotations

import io
import json

import docx
import fitz


def _make_docx_bytes(paragraphs: list[str]) -> bytes:
    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _make_pdf_bytes(pages: list[str]) -> bytes:
    doc = fitz.open()
    for txt in pages:
        page = doc.new_page()
        page.insert_textbox(fitz.Rect(48, 48, 545, 790), txt, fontsize=10)
    raw = doc.tobytes()
    doc.close()
    return raw


def test_memory_crud_sensitive_filter_and_toggle(test_client) -> None:
    client, _app, fake_groq = test_client

    # Reject sensitive secrets in memories
    bad = client.post(
        "/api/memories",
        json={"category": "General Context", "content": "My API key is gsk_secret1234567890abcdef"},
    )
    assert bad.status_code == 400
    assert "SENSITIVE_MEMORY_REJECTED" in bad.text

    bad_pw = client.post(
        "/api/memories",
        json={"category": "Preferences", "content": "password=my_secret_password_123"},
    )
    assert bad_pw.status_code == 400

    # Create, edit, retrieve, and inject into prompt
    created = client.post(
        "/api/memories",
        json={
            "category": "Projects",
            "content": "Building AURA AI spatial assistant with FastAPI and React",
            "importance": 5,
        },
    )
    assert created.status_code == 201
    mem = created.json()
    assert mem["category"] == "Projects"

    updated = client.patch(
        f"/api/memories/{mem['id']}",
        json={"content": "Building AURA AI workspace with FastAPI, SQLite, and React", "importance": 5},
    )
    assert updated.status_code == 200
    assert "SQLite" in updated.json()["content"]

    listed = client.get("/api/memories?category=Projects").json()
    assert len(listed) == 1

    # Memory enabled injects relevant memory into system prompt
    fake_groq.calls.clear()
    client.post("/api/chat", json={"message": "How is my AURA AI project structured?"})
    sys_prompt_enabled = fake_groq.calls[-1]["messages"][0]["content"]
    assert "Relevant Long-Term Memories" in sys_prompt_enabled
    assert "SQLite" in sys_prompt_enabled

    # Disable memory via preferences -> memory is no longer injected
    pref_off = client.put("/api/preferences", json={"memory_enabled": False})
    assert pref_off.status_code == 200
    assert pref_off.json()["memory_enabled"] is False

    fake_groq.calls.clear()
    client.post("/api/chat", json={"message": "How is my AURA AI project structured?"})
    sys_prompt_disabled = fake_groq.calls[-1]["messages"][0]["content"]
    assert "Relevant Long-Term Memories" not in sys_prompt_disabled

    # Re-enable, delete single, then clear all
    client.put("/api/preferences", json={"memory_enabled": True})
    del_res = client.delete(f"/api/memories/{mem['id']}")
    assert del_res.status_code == 204
    assert client.get("/api/memories").json() == []

    client.post("/api/memories", json={"category": "Goals", "content": "Ship Stage 5 cleanly"})
    clear_res = client.delete("/api/memories")
    assert clear_res.status_code == 200
    assert clear_res.json()["deleted_count"] == 1


def test_auto_memory_capture_and_personalization(test_client) -> None:
    client, _app, fake_groq = test_client

    # Update personalization preferences
    pref_res = client.put(
        "/api/preferences",
        json={
            "response_style": "concise",
            "preferred_language": "English",
            "programming_languages": "Python, TypeScript",
            "ongoing_projects": "Atlas Telemetry",
            "explanation_level": "expert",
            "custom_instructions": "Use clean bullet points.",
        },
    )
    assert pref_res.status_code == 200
    assert pref_res.json()["explanation_level"] == "expert"

    # Mock complete_json to emit extracted memory on trigger phrase
    orig_complete_json = fake_groq.complete_json

    async def _mem_complete_json(**kwargs):
        sys_txt = kwargs["messages"][0]["content"].lower()
        if "extract only durable personal facts" in sys_txt:
            return json.dumps(
                {
                    "memories": [
                        {
                            "category": "Preferences",
                            "content": "Prefers pytest fixtures for FastAPI testing",
                            "importance": 4,
                        }
                    ]
                }
            )
        return await orig_complete_json(**kwargs)

    fake_groq.complete_json = _mem_complete_json  # type: ignore[method-assign]

    sse_res = client.post(
        "/api/chat/stream",
        json={"message": "Remember that I prefer pytest fixtures for FastAPI testing"},
    )
    assert sse_res.status_code == 200
    assert '"kind": "memories"' in sse_res.text

    mems = client.get("/api/memories").json()
    assert any("pytest fixtures" in m["content"] for m in mems)

    chat_call = [c for c in fake_groq.calls if c.get("kind") != "complete_text"][-1]
    sys_txt = chat_call["messages"][0]["content"]
    assert "User Personalization Profile" in sys_txt
    assert "Atlas Telemetry" in sys_txt
    assert "expert" in sys_txt

    # Explicit "don't remember" user request must NEVER trigger memory capture
    before_count = len(client.get("/api/memories").json())
    no_mem_res = client.post(
        "/api/chat/stream",
        json={"message": "Please don't remember that I prefer blue keyboards or live in Mars Colony."},
    )
    assert no_mem_res.status_code == 200
    assert len(client.get("/api/memories").json()) == before_count


def test_docx_pdf_txt_multi_doc_retrieval_and_security(test_client) -> None:
    client, _app, fake_groq = test_client

    # Upload PDF, DOCX, and TXT (also verify path traversal sanitization & no storage_path exposure)
    pdf_bytes = _make_pdf_bytes([
        "Page 1 intro about solar arrays.",
        "Page 2 detail: Orion inverter operates at 98.4% efficiency.",
    ])
    docx_bytes = _make_docx_bytes([
        "Project Falcon Architecture Spec",
        "Falcon uses PostgreSQL read replicas with 12ms latency.",
    ])
    txt_bytes = b"Deployment Checklist: Verify TLS 1.3 and run smoke tests."

    up_pdf = client.post(
        "/api/documents/upload",
        files={"file": ("../../evil/solar.pdf", pdf_bytes, "application/pdf")},
    )
    assert up_pdf.status_code == 201
    doc_pdf = up_pdf.json()
    assert doc_pdf["filename"] == "solar.pdf"
    assert "storage_path" not in doc_pdf

    up_docx = client.post(
        "/api/documents/upload",
        files={
            "file": (
                "falcon.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up_docx.status_code == 201
    doc_docx = up_docx.json()
    assert doc_docx["chunk_count"] >= 1

    up_txt = client.post(
        "/api/documents/upload",
        files={"file": ("checklist.txt", txt_bytes, "text/plain")},
    )
    assert up_txt.status_code == 201
    doc_txt = up_txt.json()

    # Reopen document & inspect detail (must not leak server path)
    detail = client.get(f"/api/documents/{doc_pdf['id']}")
    assert detail.status_code == 200
    d_json = detail.json()
    assert "storage_path" not in d_json
    assert "98.4%" in d_json["preview_text"]
    assert any(ch["page_label"] == "Page 2" for ch in d_json["chunks"])

    # Multi-document retrieval query across PDF + DOCX + TXT
    fake_groq.calls.clear()
    multi = client.post(
        "/api/chat",
        json={
            "message": "Compare Orion inverter efficiency from solar.pdf, Falcon latency from falcon.docx, and TLS from checklist.txt",
            "document_ids": [doc_pdf["id"], doc_docx["id"], doc_txt["id"]],
        },
    )
    assert multi.status_code == 200
    sys_prompt = fake_groq.calls[-1]["messages"][0]["content"]
    assert "solar.pdf [Page 2]" in sys_prompt
    assert "98.4%" in sys_prompt
    assert "falcon.docx" in sys_prompt
    assert "12ms latency" in sys_prompt
    assert "checklist.txt" in sys_prompt


def test_conversation_search_across_messages_and_rename(test_client) -> None:
    client, _app, _fake = test_client

    r1 = client.post("/api/chat", json={"message": "Discuss hyperdrive coolant calibration"})
    cid = r1.json()["conversation_id"]

    client.patch(f"/api/conversations/{cid}", json={"title": "Renamed Hardware Thread"})
    # Search by message body keyword not in title
    hits = client.get("/api/conversations?search=hyperdrive").json()
    assert len(hits) == 1
    assert hits[0]["title"] == "Renamed Hardware Thread"
