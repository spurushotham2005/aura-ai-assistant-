"""Pydantic schemas for Stage 7 live web search, deep research, URL summary, and history."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.memory import MemoryCategory

ResearchMode = Literal["web_search", "deep", "webpage", "comparison"]


class ResearchStatusOut(BaseModel):
    jina_configured: bool = False
    tavily_configured: bool = False
    provider: str = "jina"
    web_fetch_enabled: bool = True
    max_search_results: int
    research_rate_limit_rpm: int
    modes: list[str]


class ResearchRunRequest(BaseModel):
    query: str = Field(default="", max_length=4000)
    mode: ResearchMode = "web_search"
    target_url: str | None = Field(default=None, max_length=2048)
    conversation_id: str | None = None
    provider: str | None = Field(default=None, max_length=24)
    model: str | None = Field(default=None, max_length=120)
    save_report: bool = True


class SummarizeUrlRequest(BaseModel):
    url: str = Field(..., min_length=4, max_length=2048)
    question: str | None = Field(default=None, max_length=1000)
    conversation_id: str | None = None
    provider: str | None = Field(default=None, max_length=24)
    model: str | None = Field(default=None, max_length=120)
    save_report: bool = True


class CitationOut(BaseModel):
    index: int
    title: str
    url: str
    domain: str = ""
    description: str = ""
    published_date: str | None = None
    reliability: str = "standard"


class ResearchReportOut(BaseModel):
    id: str
    conversation_id: str | None = None
    message_id: str | None = None
    query: str
    mode: str
    title: str
    summary: str
    report_markdown: str
    sub_questions: list[str] = Field(default_factory=list)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    is_saved: bool = False
    created_at: str
    updated_at: str


class ResearchReportUpdate(BaseModel):
    is_saved: bool | None = None
    title: str | None = Field(default=None, min_length=1, max_length=220)


class SaveResearchMemoryRequest(BaseModel):
    category: MemoryCategory = "General Context"
    importance: int = Field(default=3, ge=1, le=5)
    note: str | None = Field(default=None, max_length=400)


class SummarizeUrlResponse(BaseModel):
    url: str
    title: str
    summary: str
    markdown: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    report: ResearchReportOut | None = None
