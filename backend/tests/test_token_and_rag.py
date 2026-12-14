"""Tests for TPM token budgeting, small/large PDF chunking & RAG, history compaction, and 413 retries."""

from __future__ import annotations

from types import SimpleNamespace

import fitz
import groq
import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import GroqRateLimitError
from app.services.doc_rag import chunk_document, retrieve_relevant_chunks
from app.services.groq_client import GroqClientService
from app.services.token_manager import compact_messages, compute_token_budget, estimate_messages_tokens


def _build_pdf_bytes(pages: list[str]) -> bytes:
    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(fitz.Rect(48, 48, 545, 790), text, fontsize=9)
    data = doc.tobytes()
    doc.close()
    return data


def test_token_budget_and_emergency_compaction() -> None:
    settings = Settings(GROQ_API_KEY="", GROQ_TPM_LIMIT=8000, SAFE_REQUEST_TOKEN_BUDGET=6000)
    budget = compute_token_budget(settings)
    assert budget.safe_total_budget <= 6000
    assert budget.max_input_tokens + budget.max_completion_tokens <= 6000

    huge_messages = [
        {"role": "system", "content": "Document context: " + ("alpha beta gamma " * 1500)},
        {"role": "user", "content": "Old question 1 " * 120},
        {"role": "assistant", "content": "Old answer 1 " * 120},
        {"role": "user", "content": "What is the key metric?"},
    ]
    assert estimate_messages_tokens(huge_messages) > 6000
    compacted = compact_messages(huge_messages, target_input_tokens=2200)
    assert estimate_messages_tokens(compacted) <= 2200
    assert compacted[-1]["content"] == "What is the key metric?"


def test_small_and_large_pdf_chunking_retrieval_and_summarization(test_client) -> None:
    client, _app, fake_groq = test_client

    # 1. Small 1-page PDF upload & Q&A
    small_pdf = _build_pdf_bytes(["Project Vega is a lightweight telemetry gateway costing $1,200."])
    small_up = client.post(
        "/api/documents/upload",
        files={"file": ("small.pdf", small_pdf, "application/pdf")},
    )
    assert small_up.status_code == 201
    small_doc = small_up.json()
    assert small_doc["chunk_count"] >= 1

    small_qa = client.post(
        "/api/chat",
        json={"message": "How much does Project Vega cost?", "document_ids": [small_doc["id"]]},
    )
    assert small_qa.status_code == 200
    assert "Project Vega" in fake_groq.calls[-1]["messages"][0]["content"]

    # 2. Large 22-page PDF (>40,000 chars -> would blow past 8,000 TPM without chunked RAG)
    pages = []
    for p in range(1, 23):
        filler = (f"Section {p} general operational telemetry and baseline metrics overview. " * 28)
        if p == 17:
            filler += "\nUnique Finding: The Quantum Flux Capacitor budget allocation is $92,450 for Phase 3."
        pages.append(filler)

    large_pdf = _build_pdf_bytes(pages)
    large_up = client.post(
        "/api/documents/upload",
        files={"file": ("large_report.pdf", large_pdf, "application/pdf")},
    )
    assert large_up.status_code == 201
    large_doc = large_up.json()
    assert large_doc["chunk_count"] >= 10
    assert large_doc["char_count"] > 20_000

    # Retrieval-based Q&A retrieves Page 17 while staying strictly under 6,000 prompt tokens
    fake_groq.calls.clear()
    qa_res = client.post(
        "/api/chat",
        json={
            "message": "What is the Quantum Flux Capacitor budget allocation?",
            "document_ids": [large_doc["id"]],
        },
    )
    assert qa_res.status_code == 200
    qa_prompt_msgs = fake_groq.calls[-1]["messages"]
    assert "$92,450" in qa_prompt_msgs[0]["content"]
    assert estimate_messages_tokens(qa_prompt_msgs) < 4800

    # Multi-batch large PDF summarization emits section progress & keeps every batch small
    fake_groq.calls.clear()
    sum_res = client.post(
        "/api/chat/stream",
        json={
            "message": "Summarize this entire large report document",
            "document_ids": [large_doc["id"]],
        },
    )
    assert sum_res.status_code == 200
    assert "processing_document" in sum_res.text
    summary_batch_calls = [c for c in fake_groq.calls if c.get("kind") == "complete_text"]
    assert len(summary_batch_calls) >= 2
    for call in summary_batch_calls:
        assert estimate_messages_tokens(call["messages"]) < 4800


def test_conversation_history_summarization_preserves_budget(test_client) -> None:
    client, _app, fake_groq = test_client

    conv = client.post("/api/conversations", json={"title": "Long Thread"}).json()
    cid = conv["id"]

    # Create 8 verbose turns to exceed history token cap
    for idx in range(8):
        client.post(
            "/api/chat",
            json={
                "conversation_id": cid,
                "message": f"Turn {idx} detailed technical context " + ("word " * 140),
                "agent_id": "conversational",
            },
        )

    fake_groq.calls.clear()
    final_turn = client.post(
        "/api/chat",
        json={
            "conversation_id": cid,
            "message": "Given our history, what is the next step?",
            "agent_id": "conversational",
        },
    )
    assert final_turn.status_code == 200
    last_call = [c for c in fake_groq.calls if c.get("kind") != "complete_text"][-1]
    assert "Conversation Memory Summary" in last_call["messages"][0]["content"]
    assert estimate_messages_tokens(last_call["messages"]) < 4800


async def test_groq_413_retry_compaction_and_friendly_error(monkeypatch) -> None:
    settings = Settings(GROQ_API_KEY="gsk_test_dummy_key_1234567890", GROQ_TPM_LIMIT=8000)
    service = GroqClientService(settings)

    async def _no_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr("app.services.groq_client.asyncio.sleep", _no_sleep)

    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp_413 = httpx.Response(413, request=req)
    err_413 = groq.APIStatusError(
        "Error code: 413 - rate_limit_exceeded TPM Limit: 8000, Requested: 8360",
        response=resp_413,
        body={"error": {"code": "rate_limit_exceeded"}},
    )

    attempts: list[int] = []

    class _FakeCompletions:
        def __init__(self, fail_count: int) -> None:
            self.fail_count = fail_count

        async def create(self, **kwargs):
            attempts.append(estimate_messages_tokens(kwargs["messages"]))
            if len(attempts) <= self.fail_count:
                raise err_413
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="Recovered cleanly!"))]
            )

    # Case 1: Succeeds on retry after shrinking prompt size
    service._client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions(fail_count=1)))
    result = await service.complete_text(
        messages=[
            {"role": "system", "content": "Context " * 600},
            {"role": "user", "content": "Answer concisely."},
        ]
    )
    assert result == "Recovered cleanly!"
    assert len(attempts) == 2
    assert attempts[1] < attempts[0]

    # Case 2: Bounded retries stop (no infinite loop) and raise friendly GroqRateLimitError
    attempts.clear()
    service._client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions(fail_count=99)))
    with pytest.raises(GroqRateLimitError) as exc_info:
        await service.complete_text(
            messages=[
                {"role": "system", "content": "Context " * 600},
                {"role": "user", "content": "Answer concisely."},
            ]
        )
    assert len(attempts) == 4  # 1 initial + 3 retries max
    assert "token-per-minute limit" in exc_info.value.message
    assert "gsk_" not in exc_info.value.message


def test_chunk_retrieval_prefers_matching_page() -> None:
    text = "\n\n".join(
        f"--- Page {i} ---\n" + (f"Unrelated section {i}. " * 40)
        + ("Special hydrogen fuel cell efficiency is 64%." if i == 9 else "")
        for i in range(1, 13)
    )
    chunks = chunk_document(text, chunk_chars=900, overlap_chars=100)
    selected = retrieve_relevant_chunks("hydrogen fuel cell efficiency", chunks, max_tokens=1000, top_k=2)
    assert any("64%" in c["content"] for c in selected)
    assert sum(c["token_estimate"] for c in selected) <= 1000
