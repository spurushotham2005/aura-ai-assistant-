"""Base abstractions for AURA AI's extensible multi-agent system."""

from __future__ import annotations

from abc import ABC
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.services.groq_client import GroqClientService
from app.services.token_manager import compact_messages, trim_text_to_tokens

_COMPARISON_QUERY_RE = re.compile(
    r"\b(compare|comparison|versus|vs\.?|differences?\s+between|pros\s+and\s+cons|trade-?offs?)\b",
    re.IGNORECASE,
)

if TYPE_CHECKING:
    from app.db.repository import AuraRepository


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """Metadata and behavioral specification for a specialist AURA agent."""

    id: str
    name: str
    short_name: str
    tagline: str
    description: str
    accent_color: str
    icon: str
    capabilities: list[str]
    starter_prompts: list[str]
    system_prompt: str
    temperature: float = 0.6


@dataclass(slots=True)
class AgentContext:
    """Execution context handed to an agent for a single turn."""

    conversation_id: str
    user_message: str
    user_id: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)
    history_summary: str = ""
    memories: list[dict[str, Any]] = field(default_factory=list)
    preferences: dict[str, Any] = field(default_factory=dict)
    documents: list[dict[str, Any]] = field(default_factory=list)
    document_chunks: list[dict[str, Any]] = field(default_factory=list)
    productivity_items: list[dict[str, Any]] = field(default_factory=list)
    collaborator_notes: str = ""
    model: str = "openai/gpt-oss-120b"
    routing_mode: str = "auto"
    routing_reason: str = ""
    max_input_tokens: int = 4500
    max_completion_tokens: int = 1200
    max_doc_tokens: int = 2000
    voice_mode: bool = False
    voice_language: str | None = None


@dataclass(slots=True)
class AgentEvent:
    """Structured event emitted during agent execution and mapped to SSE frames."""

    event: str
    data: dict[str, Any]


class BaseAgent(ABC):
    """Abstract base class shared by all AURA specialist agents."""

    definition: AgentDefinition

    def prepare_system_prompt(self, context: AgentContext) -> str:
        """Build the system instruction enriched with personalization, memories, and document excerpts."""
        sections = [self.definition.system_prompt.strip()]

        if context.preferences:
            p = context.preferences
            pref_lines: list[str] = []
            if p.get("response_style") and p.get("response_style") != "balanced":
                pref_lines.append(f"- Preferred response style: {p['response_style']}")
            if p.get("preferred_language") and p.get("preferred_language") != "English":
                pref_lines.append(f"- Preferred language: {p['preferred_language']}")
            if p.get("explanation_level") and p.get("explanation_level") != "intermediate":
                pref_lines.append(f"- Explanation level: {p['explanation_level']}")
            if p.get("programming_languages") and p.get("programming_languages") != "Python, JavaScript, React":
                pref_lines.append(f"- Primary programming stack: {p['programming_languages']}")
            if p.get("ongoing_projects"):
                pref_lines.append(f"- Ongoing projects: {p['ongoing_projects']}")
            if p.get("custom_instructions"):
                pref_lines.append(f"- User instructions: {p['custom_instructions']}")
            if pref_lines:
                sections.append("User Personalization Profile:\n" + trim_text_to_tokens("\n".join(pref_lines), 220))

        if context.memories:
            mem_lines = "\n".join(
                f"- [{m['category']}] {m['content']}" for m in context.memories
            )
            sections.append(
                "Relevant Long-Term Memories (use naturally when helpful):\n"
                + trim_text_to_tokens(mem_lines, 240)
            )

        if context.history_summary:
            sections.append(
                "Conversation Memory Summary (earlier turns condensed for token efficiency):\n"
                + trim_text_to_tokens(context.history_summary.strip(), 260)
            )

        if context.document_chunks:
            doc_blocks: list[str] = []
            for ch in context.document_chunks:
                fname = ch.get("filename") or "Document"
                page = ch.get("page_label") or f"Chunk {ch.get('chunk_index', 0) + 1}"
                doc_blocks.append(f"### {fname} [{page}]\n{ch['content'].strip()}")
            combined_docs = trim_text_to_tokens(
                "\n\n".join(doc_blocks),
                context.max_doc_tokens,
            )
            sections.append(
                "Relevant Attached Document Excerpts (ground answers strictly in these passages and cite filenames/pages):\n\n"
                + combined_docs
            )
        elif context.documents:
            # Fallback if chunks were not precomputed (e.g., direct unit tests)
            doc_blocks = []
            for doc in context.documents:
                header = f"### Document: {doc['filename']} ({doc.get('mime_type', 'text')})"
                body = (doc.get("extracted_text") or "").strip()
                if body:
                    doc_blocks.append(f"{header}\n{body}")
            if doc_blocks:
                combined_docs = trim_text_to_tokens("\n\n".join(doc_blocks), context.max_doc_tokens)
                sections.append(
                    "Attached Reference Documents (ground answers in these contents and cite filenames/pages):\n\n"
                    + combined_docs
                )

        if context.productivity_items:
            open_items = [i for i in context.productivity_items if i.get("status") != "done"][:10]
            if open_items:
                formatted = "\n".join(
                    f"- [{i['kind'].upper()} | {i['priority']} | {i['status']}] {i['title']}"
                    + (f" (Due: {i['due_at']})" if i.get("due_at") else "")
                    for i in open_items
                )
                sections.append(f"User's Active Tasks & Notes Snapshot:\n{trim_text_to_tokens(formatted, 280)}")

        if context.collaborator_notes:
            sections.append(
                "Cross-Agent Brief (synthesized by specialist collaborator before handoff):\n"
                + trim_text_to_tokens(context.collaborator_notes.strip(), 500)
            )

        if context.voice_mode:
            lang_hint = (
                f" Respond naturally in the user's conversation language ({context.voice_language}) "
                f"using its proper native script unless they ask for another language."
                if context.voice_language and context.voice_language not in ("auto", "unknown")
                else " Respond in the same language and script the user used."
            )
            sections.append(
                "Live Voice Assistant Mode Rules:\n"
                "- Write concise, clear, natural spoken sentences suitable for immediate text-to-speech playback.\n"
                "- Avoid markdown tables, heavy formatting, or filler preambles."
                + lang_hint
            )
        else:
            is_comparison = bool(_COMPARISON_QUERY_RE.search(context.user_message or ""))
            table_rule = (
                "- Comparison Format: Include one clean Markdown comparison table if it clarifies key differences side-by-side, accompanied by natural prose paragraphs."
                if is_comparison
                else "- NO TABLES POLICY: Write exclusively using natural prose paragraphs, clear headings, bullet lists, numbered steps, and fenced code blocks. Never output Markdown tables anywhere in your response—describe categories, subtypes, concepts, or properties using fluent paragraphs and bullet lists."
            )
            sections.append(
                "Response Formatting & Style Policy (Natural ChatGPT-Style Prose):\n"
                "- Write naturally in clear, fluent paragraphs tailored to the user's question rather than forcing a rigid template.\n"
                "- Simple questions: give a direct, conversational explanation in clear prose.\n"
                "- Educational/conceptual questions: provide thorough theoretical explanations with concrete real-world examples using headings (##, ###), paragraphs, and bullet points.\n"
                "- Procedural/how-to requests: use numbered steps (1., 2., 3.) with clear explanations.\n"
                + table_rule
                + "\n- Technical/programming questions: explain concepts cleanly in prose first, place ALL multi-line code in separate language-tagged fenced code blocks (e.g., ```java, ```python, ```javascript, ```html, ```css, ```sql, ```json), put multiple code examples in separate fenced blocks, and explain the code/output afterward in prose.\n"
                "- Highlight only genuinely important definitions, key takeaways, or warnings sparingly using a concise Markdown blockquote (`> **Key Takeaway:** ...`, `> **Important:** ...`, `> **Definition:** ...`) — never highlight every paragraph.\n"
                "- NEVER write SVG, HTML, CSS, or Python code as a substitute when a user asks for a picture or visual artwork (explain if image generation is unavailable instead unless they explicitly requested source code)."
            )

        return "\n\n".join(sections)

    def build_messages(self, context: AgentContext) -> list[dict[str, str]]:
        """Assemble Groq chat messages strictly fitted inside the token budget."""
        messages: list[dict[str, str]] = [
            {"role": "system", "content": self.prepare_system_prompt(context)}
        ]
        for msg in context.history:
            role = msg.get("role")
            content = (msg.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})

        if not context.voice_mode and not _COMPARISON_QUERY_RE.search(context.user_message or ""):
            messages.append(
                {
                    "role": "system",
                    "content": (
                        "Format instruction for this turn: Write in natural prose paragraphs, headings, "
                        "bullet points, or numbered steps (plus fenced code blocks if sharing code). "
                        "Do NOT generate any Markdown table in your response."
                    ),
                }
            )

        messages.append({"role": "user", "content": context.user_message})
        return compact_messages(messages, context.max_input_tokens)

    async def stream_execute(
        self,
        context: AgentContext,
        groq: GroqClientService,
    ) -> AsyncIterator[AgentEvent]:
        """Stream token events from Groq and yield final usage telemetry."""
        messages = self.build_messages(context)
        yield AgentEvent(event="status", data={"stage": "generating", "agent_id": self.definition.id})

        prompt_tokens = 0
        completion_tokens = 0
        chunks: list[str] = []
        stream_started = time.perf_counter()
        ttft_ms: int | None = None

        async for token in groq.stream_chat(
            messages=messages,
            model=context.model,
            temperature=self.definition.temperature,
            max_tokens=context.max_completion_tokens,
        ):
            if token.delta:
                if ttft_ms is None:
                    ttft_ms = int((time.perf_counter() - stream_started) * 1000)
                chunks.append(token.delta)
                yield AgentEvent(event="token", data={"delta": token.delta})
            if token.is_final:
                prompt_tokens = token.prompt_tokens
                completion_tokens = token.completion_tokens

        yield AgentEvent(
            event="_internal_complete",
            data={
                "full_text": "".join(chunks),
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "ttft_ms": ttft_ms,
            },
        )

    async def post_process(
        self,
        *,
        full_text: str,
        context: AgentContext,
        groq: GroqClientService,
        repo: AuraRepository,
    ) -> list[AgentEvent]:
        """Optional hook for side-effects (e.g., persisting structured productivity items)."""
        return []
