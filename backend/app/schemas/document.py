"""Pydantic schemas for document uploads and metadata."""

from __future__ import annotations

from pydantic import BaseModel


class DocumentOut(BaseModel):
    id: str
    conversation_id: str | None = None
    filename: str
    mime_type: str
    size_bytes: int
    char_count: int
    chunk_count: int = 0
    created_at: str


class DocumentChunkOut(BaseModel):
    chunk_index: int
    page_label: str
    content: str
    token_estimate: int


class DocumentDetailOut(DocumentOut):
    preview_text: str
    summary: str = ""
    chunks: list[DocumentChunkOut] = []
