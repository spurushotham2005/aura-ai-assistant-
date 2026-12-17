"""Live Web Research, Deep Research, Website Summarization, and Comparison Orchestrator."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from typing import Any

from app.agents.base import AgentContext, AgentEvent
from app.core.config import Settings
from app.core.exceptions import AuraError, SearchNotConfiguredError, WebFetchError, sanitize_error_message
from app.db.repository import AuraRepository
from app.services.citation_formatter import build_citations, ensure_references_section
from app.services.groq_client import GroqClientService
from app.services.provider_router import MultiProviderLLMService, infer_provider_from_model
from app.services.sarvam_client import SarvamClientService
from app.services.token_manager import (
    compact_messages,
    compute_token_budget,
    estimate_tokens,
    trim_text_to_tokens,
)
from app.services.web_extractor import WebContentExtractor
from app.services.web_search import JinaSearchService

_URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+", re.IGNORECASE)
_COMPARISON_RE = re.compile(
    r"\b(compare|comparison|versus|vs\.?|differences?\s+between|pros\s+and\s+cons)\b",
    re.IGNORECASE,
)
_DEEP_RESEARCH_RE = re.compile(
    r"\b(deep\s+research|comprehensive\s+report|full\s+research\s+report|in-depth\s+report)\b",
    re.IGNORECASE,
)

# Social/video hosts that routinely stall Jina Reader for 20-30s+ while returning gated boilerplate.
# They remain kept as search snippet citations, just skipped during full-page Jina Reader enrichment.
_SKIP_READER_DOMAINS = frozenset(
    {
        "reddit.com",
        "old.reddit.com",
        "youtube.com",
        "m.youtube.com",
        "youtu.be",
        "twitter.com",
        "x.com",
        "instagram.com",
        "facebook.com",
        "tiktok.com",
        "linkedin.com",
        "pinterest.com",
        "quora.com",
    }
)


def _is_slow_reader_domain(domain: str) -> bool:
    host = (domain or "").strip().lower().removeprefix("www.")
    if not host:
        return False
    return host in _SKIP_READER_DOMAINS or any(host.endswith(f".{d}") for d in _SKIP_READER_DOMAINS)
_LIVE_WEB_HINT_RE = re.compile(
    r"\b(latest|recent|current|news|today|2024|2025|2026|2027|search\s+(the\s+)?(web|internet)|"
    r"look\s+up|find\s+(online|the\s+best|sources)|developments?|trends?|company|product|release|announcement|"
    r"summarize\s+this\s+website)\b",
    re.IGNORECASE,
)


def extract_first_url(text: str) -> str | None:
    match = _URL_RE.search(text or "")
    if not match:
        return None
    return match.group(0).rstrip(".,;:!?)")


def classify_research_intent(
    query: str,
    *,
    explicit_mode: str | None = None,
) -> tuple[str, str | None]:
    """Resolve effective research mode ('web_search'|'deep'|'webpage'|'comparison'|'offline') and optional URL."""
    url = extract_first_url(query)
    normalized = (explicit_mode or "").strip().lower()
    if normalized in ("web_search", "deep", "webpage", "comparison"):
        return normalized, url

    if url:
        return "webpage", url
    if _DEEP_RESEARCH_RE.search(query):
        return "deep", None
    if _COMPARISON_RE.search(query):
        return "comparison", None
    if _LIVE_WEB_HINT_RE.search(query):
        return "web_search", None
    return "offline", None


def should_run_research_pipeline(
    query: str,
    *,
    explicit_mode: str | None,
    search_configured: bool | None = None,
    tavily_configured: bool | None = None,
) -> bool:
    """Decide whether a turn requires the dedicated ResearchOrchestrator pipeline."""
    is_configured = bool(search_configured if search_configured is not None else tavily_configured)
    mode, url = classify_research_intent(query, explicit_mode=explicit_mode)
    if explicit_mode and explicit_mode.strip().lower() in ("web_search", "deep", "webpage", "comparison"):
        return True
    if mode == "webpage" and url:
        return True
    if mode == "deep":
        return True
    if mode in ("web_search", "comparison") and is_configured:
        return True
    if mode == "web_search" and re.search(
        r"\b(search\s+(the\s+)?(web|internet)|latest|recent\s+developments?|summarize\s+this\s+website)\b",
        query or "",
        re.IGNORECASE,
    ):
        return True
    return False


def _select_diverse_sources(results: list[dict[str, Any]], *, limit: int) -> list[dict[str, Any]]:
    """Prioritize domain diversity before taking second pages from the same site."""
    primary: list[dict[str, Any]] = []
    overflow: list[dict[str, Any]] = []
    seen_domains: set[str] = set()

    for item in results:
        domain = item.get("domain") or ""
        if domain and domain not in seen_domains:
            seen_domains.add(domain)
            primary.append(item)
        else:
            overflow.append(item)

    combined = primary + overflow
    return combined[:limit]


def _derive_report_title(query: str, mode: str, page_title: str | None = None) -> str:
    if page_title:
        return page_title[:120]
    clean = " ".join((query or "").split())
    if len(clean) <= 72:
        return clean or f"AURA {mode.replace('_', ' ').title()}"
    return f"{clean[:69].rsplit(' ', 1)[0]}..."


def _extract_concise_summary(markdown_text: str) -> str:
    lines = [
        ln.strip("#>* ").strip()
        for ln in (markdown_text or "").splitlines()
        if ln.strip() and not ln.strip().startswith("#") and not ln.strip().startswith("|")
    ]
    joined = " ".join(lines)
    if len(joined) <= 280:
        return joined
    return f"{joined[:277].rsplit(' ', 1)[0]}..."


class ResearchOrchestrator:
    """Coordinates live Jina AI search, SSRF-safe Jina Reader webpage extraction, deep research, and persistence."""

    def __init__(
        self,
        *,
        settings: Settings,
        groq: GroqClientService,
        search_service: JinaSearchService,
        extractor: WebContentExtractor,
        sarvam: SarvamClientService | None = None,
        provider_router: MultiProviderLLMService | None = None,
    ) -> None:
        self.settings = settings
        self.groq = groq
        self.sarvam = sarvam or SarvamClientService(settings)
        self.search_service = search_service
        self.extractor = extractor
        self.provider_router = provider_router or MultiProviderLLMService(
            settings=settings,
            groq=groq,
            sarvam=self.sarvam,
        )

    async def _plan_sub_questions(
        self,
        topic: str,
        *,
        llm_client: Any = None,
        model: str | None = None,
    ) -> list[str]:
        """Decompose a broad topic into 2-3 focused search angles."""
        clean_topic = trim_text_to_tokens(topic, 180)
        planner = llm_client or self.groq
        if not planner.is_configured:
            return [
                f"{clean_topic} overview key findings",
                f"{clean_topic} latest developments comparison",
                f"{clean_topic} limitations challenges",
            ]
        planner_provider = getattr(planner, "provider_id", None) or infer_provider_from_model(model) or "groq"
        if planner_provider == "sarvam":
            planner_model = (
                model if (model and model.startswith("sarvam-")) else self.settings.default_sarvam_model
            )
        else:
            planner_model = self.settings.router_groq_model
        try:
            raw = await asyncio.wait_for(
                planner.complete_json(
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Break the research topic into 3 distinct web search sub-questions covering: "
                                "(1) recent facts/developments, (2) comparisons/alternatives/best practices, and "
                                "(3) limitations/challenges. Return strict JSON: "
                                '{"sub_questions": ["q1", "q2", "q3"]}. Keep each under 14 words.'
                            ),
                        },
                        {"role": "user", "content": clean_topic},
                    ],
                    model=planner_model,
                    temperature=0.2,
                    max_tokens=220,
                ),
                timeout=5.0,
            )
            parsed = json.loads(raw)
            items = [
                " ".join(str(q).split())[:140]
                for q in (parsed.get("sub_questions") or [])
                if str(q).strip()
            ]
            if items:
                return items[:3]
        except Exception:
            pass
        return [
            f"{clean_topic} latest developments",
            f"{clean_topic} comparison advantages disadvantages",
            f"{clean_topic} limitations real-world adoption",
        ]

    def _build_sources_context_block(
        self,
        citations: list[dict[str, Any]],
        raw_sources: list[dict[str, Any]],
        *,
        max_tokens: int,
    ) -> str:
        by_url = {s.get("url"): s for s in raw_sources if s.get("url")}
        per_source_tokens = min(1400, max(300, max_tokens // max(1, len(citations))))
        blocks: list[str] = []
        for c in citations:
            src = by_url.get(c["url"], {})
            body = src.get("content") or src.get("raw_content") or src.get("snippet") or c.get("description") or ""
            date_label = f" | Published: {c['published_date']}" if c.get("published_date") else ""
            blocks.append(
                f"[{c['index']}] {c['title']} ({c['url']} | Reliability: {c.get('reliability', 'standard')}{date_label})\n"
                f"Excerpt: {trim_text_to_tokens(str(body), per_source_tokens)}"
            )
        return trim_text_to_tokens("\n\n".join(blocks), max_tokens)

    @staticmethod
    def _system_instruction_for_mode(
        *,
        mode: str,
        citations: list[dict[str, Any]],
        has_live_sources: bool,
        preferences: dict[str, Any] | None,
        memories: list[dict[str, Any]] | None,
    ) -> str:
        sections: list[str] = []

        if mode == "deep":
            sections.append(
                "You are AURA's Deep Research Engine producing an authoritative, grounded research report.\n"
                "Format strictly using these exact 8 Markdown sections in order:\n"
                "## 1. Executive Summary\n"
                "## 2. Introduction\n"
                "## 3. Key Findings\n"
                "## 4. Detailed Analysis\n"
                "## 5. Comparisons\n"
                "## 6. Limitations\n"
                "## 7. Conclusion\n"
                "## 8. References\n\n"
                "Rules:\n"
                "- Cite retrieved web sources inline with [1], [2], etc. ONLY using URLs provided below.\n"
                "- Distinguish clearly between Retrieved Source Findings, Agreements/Disagreements across sources, Facts vs Opinions, and Missing Information (in Limitations).\n"
                "- In section 5 (Comparisons), include a clean Markdown comparison table whenever comparing technologies, models, or options.\n"
                "- Do not invent sources, metrics, or dates absent from the retrieved excerpts."
            )
        elif mode == "webpage":
            sections.append(
                "You are AURA's Webpage Intelligence Analyst.\n"
                "Analyze the safely retrieved webpage content below and organize your response with:\n"
                "### Overview\n"
                "### Key Takeaways\n"
                "### Direct Answer & Analysis (if the user asked a specific question)\n"
                "### Source Attribution\n"
                "Rules:\n"
                "- Ground every summary point strictly in the retrieved webpage text.\n"
                "- Clearly separate extracted webpage statements from your own concise explanation.\n"
                "- Do not extrapolate beyond what the page says."
            )
        elif mode == "comparison":
            sections.append(
                "You are AURA's Comparison Engine.\n"
                "Compare the requested technologies, AI models, products, or approaches objectively.\n"
                "Structure:\n"
                "1. Quick Verdict & Summary\n"
                "2. Structured Markdown Comparison Table (Key Dimensions, Advantages, Disadvantages, Ideal Use Cases)\n"
                "3. Source Agreement, Trade-offs & Gaps\n"
                + (
                    "4. References (using inline [1], [2] strictly from retrieved web sources below)\n"
                    if has_live_sources
                    else "4. Knowledge Basis Note (explicitly state that live web search was not active for this comparison)\n"
                )
            )
        else:
            sections.append(
                "You are AURA's Live Web Research Agent.\n"
                "Analyze the retrieved multi-source web results below and write a crisp, well-structured answer:\n"
                "- Separate Retrieved Web Findings (inline citations [1], [2]) from AURA's Synthesis & Context.\n"
                "- Highlight cross-source agreement, any discrepancies, facts vs opinions, and any information gaps.\n"
                "- Include a clean References section at the end referencing ONLY the provided sources."
            )

        if preferences:
            sections.append(
                f"User Preferences: style={preferences.get('response_style', 'balanced')}, "
                f"language={preferences.get('preferred_language', 'English')}, "
                f"level={preferences.get('explanation_level', 'intermediate')}."
            )

        if memories:
            mem_lines = "\n".join(f"- [{m['category']}] {m['content']}" for m in memories[:4])
            sections.append("Relevant User Memories:\n" + trim_text_to_tokens(mem_lines, 180))

        return "\n\n".join(sections)

    async def _enrich_top_sources_with_reader(
        self,
        raw_sources: list[dict[str, Any]],
        *,
        limit: int = 2,
        per_page_timeout: float = 5.5,
        overall_timeout: float = 6.5,
    ) -> None:
        """Read top fast, high-reliability URLs via Jina Reader in parallel.

        Skips slow social/video hosts and uses asyncio.wait so completed fast pages
        are preserved even when a slow straggler times out (falling back to search snippets).
        """
        if not self.extractor.settings.is_jina_configured:
            return
        reliability_rank = {"high": 0, "standard": 1, "low": 2}
        eligible = [
            s
            for s in raw_sources
            if s.get("url") and not _is_slow_reader_domain(str(s.get("domain") or ""))
        ]
        eligible.sort(key=lambda s: (reliability_rank.get(str(s.get("reliability") or "standard"), 1), -float(s.get("score") or 0.0)))
        candidates = eligible[:limit]
        if not candidates:
            return

        task_to_src = {
            asyncio.create_task(
                self.extractor.fetch_and_extract(
                    str(src["url"]),
                    timeout_seconds=per_page_timeout,
                    max_retries=0,
                )
            ): src
            for src in candidates
        }
        done, pending = await asyncio.wait(
            task_to_src.keys(),
            timeout=overall_timeout,
            return_when=asyncio.ALL_COMPLETED,
        )
        for pending_task in pending:
            pending_task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

        for task in done:
            src = task_to_src[task]
            try:
                result = task.result()
            except Exception:
                continue
            if isinstance(result, dict) and result.get("content"):
                src["content"] = result["content"]
                src["raw_content"] = result["content"]
                if result.get("published_date") and not src.get("published_date"):
                    src["published_date"] = result["published_date"]

    async def execute_research(
        self,
        *,
        repo: AuraRepository,
        user_id: str,
        query: str,
        explicit_mode: str | None = None,
        target_url: str | None = None,
        conversation_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        history: list[dict[str, Any]] | None = None,
        history_summary: str = "",
        preferences: dict[str, Any] | None = None,
        memories: list[dict[str, Any]] | None = None,
        save_report: bool = True,
        extra_doc_chunks: list[dict[str, Any]] | None = None,
        existing_plan: Any | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """Run end-to-end live web search / deep research / URL summary / comparison and stream progress."""
        cleaned_query = (query or "").strip()
        mode, detected_url = classify_research_intent(cleaned_query, explicit_mode=explicit_mode)
        resolved_url = (target_url or "").strip() or detected_url
        if mode == "offline":
            mode = "web_search"
        if resolved_url and (mode == "webpage" or (explicit_mode == "webpage")):
            mode = "webpage"

        self.provider_router.sync_clients(groq=self.groq, sarvam=self.sarvam)
        plan = existing_plan if existing_plan is not None else await self.provider_router.plan_execution(
            user_message=cleaned_query,
            requested_provider=provider,
            requested_model=model,
            agent_id="research",
            estimated_tokens=2800 if mode == "deep" else 1600,
            research_mode=mode,
        )
        effective_provider = plan.primary_provider
        effective_model = plan.primary_model
        active_llm = self.provider_router.get_client(effective_provider)
        fallback_used = False
        models_used: list[dict[str, str]] = [
            {"provider": effective_provider, "model": effective_model, "role": "research_synthesizer"}
        ]

        budget = compute_token_budget(self.settings)

        citations: list[dict[str, Any]] = []
        raw_sources: list[dict[str, Any]] = []
        sub_questions: list[str] = []
        page_title: str | None = None

        # Step 1: Retrieve real information per mode
        if mode == "webpage":
            if not resolved_url:
                raise WebFetchError("Please provide a valid http:// or https:// webpage URL to summarize.")
            yield AgentEvent(
                event="status",
                data={
                    "stage": "fetching_url",
                    "mode": "webpage",
                    "message": "Validating URL security (SSRF protection) and reading webpage via Jina Reader...",
                },
            )
            extracted = await self.extractor.fetch_and_extract(resolved_url)
            raw_sources = [extracted]
            citations = build_citations(raw_sources, max_citations=1)
            page_title = extracted.get("title")
            yield AgentEvent(
                event="status",
                data={
                    "stage": "summarizing_url",
                    "mode": "webpage",
                    "sources_count": len(citations),
                    "message": f"Extracted {extracted.get('char_count', 0):,} characters from {extracted.get('domain')} via Jina Reader. Summarizing...",
                },
            )

        elif mode == "deep":
            if not self.search_service.is_configured:
                raise SearchNotConfiguredError()

            yield AgentEvent(
                event="status",
                data={
                    "stage": "planning",
                    "mode": "deep",
                    "message": "Breaking topic into focused research sub-questions...",
                },
            )
            sub_questions = await self._plan_sub_questions(
                cleaned_query,
                llm_client=active_llm if (effective_provider == "sarvam" or not self.groq.is_configured) else self.groq,
                model=effective_model,
            )

            yield AgentEvent(
                event="status",
                data={
                    "stage": "searching",
                    "mode": "deep",
                    "sub_questions": sub_questions,
                    "message": f"Searching live sources via Jina AI across {len(sub_questions)} sub-questions...",
                },
            )
            search_tasks = [
                self.search_service.search(
                    sq,
                    max_results=4,
                    search_depth="advanced",
                    timeout_seconds=12.0,
                    max_retries=0,
                )
                for sq in sub_questions
            ]
            batches = await asyncio.gather(*search_tasks, return_exceptions=True)
            merged: list[dict[str, Any]] = []
            first_error: Exception | None = None
            for batch in batches:
                if isinstance(batch, Exception):
                    if first_error is None:
                        first_error = batch
                else:
                    merged.extend(batch)
            if not merged and first_error is not None:
                raise first_error
            raw_sources = _select_diverse_sources(merged, limit=8)
            if not raw_sources:
                raise AuraError(
                    "Jina live web search returned no verifiable public sources for this topic.",
                    code="NO_SEARCH_RESULTS",
                    status_code=404,
                )
            yield AgentEvent(
                event="status",
                data={
                    "stage": "reading_sources",
                    "mode": "deep",
                    "sources_count": len(raw_sources),
                    "message": f"Reading top authoritative sources across {len(raw_sources)} results...",
                },
            )
            await self._enrich_top_sources_with_reader(
                raw_sources,
                limit=2,
                per_page_timeout=7.5,
                overall_timeout=8.5,
            )
            citations = build_citations(raw_sources, max_citations=8)
            unique_domains = len({c["domain"] for c in citations if c.get("domain")})
            yield AgentEvent(
                event="status",
                data={
                    "stage": "analyzing",
                    "mode": "deep",
                    "sub_questions": sub_questions,
                    "sources_count": len(citations),
                    "message": f"Collected {len(citations)} sources across {unique_domains} domains via Jina AI. Writing structured Deep Research report...",
                },
            )

        else:
            # web_search or comparison
            if self.search_service.is_configured:
                yield AgentEvent(
                    event="status",
                    data={
                        "stage": "searching",
                        "mode": mode,
                        "message": "Searching multiple live internet sources via Jina AI...",
                    },
                )
                search_query = cleaned_query
                raw_hits = await self.search_service.search(
                    search_query,
                    max_results=max(4, min(6, self.settings.max_search_results)),
                    search_depth="basic",
                    timeout_seconds=12.0,
                    max_retries=1,
                )
                raw_sources = _select_diverse_sources(raw_hits, limit=6)
                if raw_sources:
                    yield AgentEvent(
                        event="status",
                        data={
                            "stage": "reading_sources",
                            "mode": mode,
                            "sources_count": len(raw_sources),
                            "message": f"Reading top sources across {len(raw_sources)} Jina AI results...",
                        },
                    )
                    await self._enrich_top_sources_with_reader(
                        raw_sources,
                        limit=2,
                        per_page_timeout=5.5,
                        overall_timeout=6.5,
                    )
                    citations = build_citations(raw_sources, max_citations=6)
                    unique_domains = len({c["domain"] for c in citations if c.get("domain")})
                    yield AgentEvent(
                        event="status",
                        data={
                            "stage": "analyzing",
                            "mode": mode,
                            "sources_count": len(citations),
                            "message": f"Analyzing {len(citations)} Jina AI sources across {unique_domains} domains...",
                        },
                    )
                elif mode == "web_search":
                    raise AuraError(
                        "Jina live web search returned no verifiable results for this query.",
                        code="NO_SEARCH_RESULTS",
                        status_code=404,
                    )
            elif mode == "web_search":
                raise SearchNotConfiguredError()
            else:
                # comparison requested while JINA_API_KEY is absent: honest model-knowledge comparison
                yield AgentEvent(
                    event="status",
                    data={
                        "stage": "analyzing",
                        "mode": "comparison",
                        "message": "Generating structured comparison (live search unavailable without JINA_API_KEY)...",
                    },
                )

        # Step 2: Assemble token-budgeted Groq prompt with retrieved evidence
        system_msg = self._system_instruction_for_mode(
            mode=mode,
            citations=citations,
            has_live_sources=bool(citations),
            preferences=preferences,
            memories=memories,
        )

        if history_summary:
            system_msg += "\n\nConversation Context Summary:\n" + trim_text_to_tokens(history_summary, 220)

        if extra_doc_chunks:
            doc_text = "\n\n".join(
                f"[{ch.get('filename', 'Document')} - {ch.get('page_label', 'Section')}]\n{ch.get('content', '')}"
                for ch in extra_doc_chunks[:4]
            )
            system_msg += "\n\nAttached Document Excerpts:\n" + trim_text_to_tokens(doc_text, 650)

        if citations:
            sources_budget = min(1950 if mode == "deep" else 1550, budget.max_doc_tokens)
            evidence_block = self._build_sources_context_block(
                citations,
                raw_sources,
                max_tokens=sources_budget,
            )
            system_msg += (
                "\n\nRETRIEVED WEB SOURCES (cite strictly by [index] — do not invent any URL):\n"
                + evidence_block
            )

        messages: list[dict[str, str]] = [{"role": "system", "content": system_msg}]
        for turn in (history or [])[-6:]:
            if turn.get("role") in ("user", "assistant") and (turn.get("content") or "").strip():
                messages.append({"role": turn["role"], "content": str(turn["content"])})

        user_prompt = cleaned_query
        if sub_questions and mode == "deep":
            q_list = "\n".join(f"- {q}" for q in sub_questions)
            user_prompt = f"{cleaned_query}\n\nSub-questions investigated:\n{q_list}"
        messages.append({"role": "user", "content": user_prompt})

        safe_messages = compact_messages(messages, budget.max_input_tokens)
        max_completion = min(1400 if mode == "deep" else budget.max_completion_tokens, budget.max_completion_tokens + 200)

        # Step 3: Stream synthesis through the selected/auto-routed LLM provider (Groq or Sarvam)
        collected_deltas: list[str] = []
        prompt_tokens = 0
        completion_tokens = 0
        emitted_any_tokens = False

        try:
            async for chunk in active_llm.stream_chat(
                messages=safe_messages,
                model=effective_model,
                temperature=0.25 if mode in ("webpage", "deep") else 0.3,
                max_tokens=max_completion,
            ):
                if chunk.delta:
                    emitted_any_tokens = True
                    collected_deltas.append(chunk.delta)
                    yield AgentEvent(event="token", data={"delta": chunk.delta})
                if chunk.is_final:
                    prompt_tokens = chunk.prompt_tokens
                    completion_tokens = chunk.completion_tokens
        except AuraError as exc:
            self.provider_router.health.record_failure(
                effective_provider,
                error=exc.message,
                hard_error=exc.status_code in (401, 402),
            )
            fb = self.provider_router.get_auto_fallback(plan, effective_provider)
            if emitted_any_tokens or fb is None:
                raise
            fb_provider, fb_model = fb
            fallback_used = True
            effective_provider = fb_provider
            effective_model = fb_model
            models_used = [
                {"provider": fb_provider, "model": fb_model, "role": "research_fallback"}
            ]
            yield AgentEvent(
                event="status",
                data={
                    "stage": "fallback",
                    "mode": mode,
                    "message": f"Failing over research synthesis to {fb_model} ({fb_provider})...",
                },
            )
            fb_llm = self.provider_router.get_client(fb_provider)
            async for chunk in fb_llm.stream_chat(
                messages=safe_messages,
                model=fb_model,
                temperature=0.25 if mode in ("webpage", "deep") else 0.3,
                max_tokens=max_completion,
            ):
                if chunk.delta:
                    collected_deltas.append(chunk.delta)
                    yield AgentEvent(event="token", data={"delta": chunk.delta})
                if chunk.is_final:
                    prompt_tokens = chunk.prompt_tokens
                    completion_tokens = chunk.completion_tokens

        self.provider_router.health.record_success(effective_provider, 250.0)

        raw_report = "".join(collected_deltas).strip()
        final_report = ensure_references_section(raw_report, citations)
        if len(final_report) > len(raw_report):
            added_refs = final_report[len(raw_report):]
            yield AgentEvent(event="token", data={"delta": added_refs})

        # Step 4: Save to SQLite research_reports for History & Saved Reports UI
        saved_report: dict[str, Any] | None = None
        if save_report and repo is not None:
            report_title = _derive_report_title(cleaned_query, mode, page_title=page_title)
            saved_report = await repo.create_research_report(
                user_id=user_id,
                query=cleaned_query,
                mode=mode,
                title=report_title,
                summary=_extract_concise_summary(final_report),
                report_markdown=final_report,
                sub_questions=sub_questions,
                sources=citations,
                conversation_id=conversation_id,
                is_saved=False,
            )

        yield AgentEvent(
            event="_internal_complete",
            data={
                "full_text": final_report,
                "prompt_tokens": prompt_tokens or estimate_tokens(system_msg + user_prompt),
                "completion_tokens": completion_tokens,
                "provider": effective_provider,
                "model": effective_model,
                "model_mode": plan.mode,
                "execution_strategy": plan.strategy,
                "routing_reason": plan.reason,
                "models_used": models_used,
                "fallback_used": fallback_used,
                "research_mode": mode,
                "sub_questions": sub_questions,
                "citations": citations,
                "research_report": saved_report,
            },
        )
