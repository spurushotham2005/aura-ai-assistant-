"""AURA AI Coordinator / Orchestrator with token budgeting, RAG retrieval, and history compaction."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from typing import Any

from app.agents.base import AgentContext, AgentEvent
from app.agents.registry import AgentRegistry
from app.core.config import Settings
from app.core.exceptions import AuraError, sanitize_error_message
from app.db.auth_repository import AuthRepository
from app.db.repository import AuraRepository
from app.services.doc_rag import (
    batch_chunks_for_summary,
    chunk_document,
    is_summary_request,
    retrieve_relevant_chunks,
)
from app.services.groq_client import GroqClientService
from app.services.history_manager import prepare_conversation_history
from app.services.image_manager import ImageGenerationManager
from app.services.memory_manager import extract_and_store_memories, retrieve_relevant_memories
from app.services.pollinations_client import PollinationsClientService
from app.services.provider_manager import SPEED_MODE_AUTO, normalize_speed_mode
from app.services.provider_router import (
    AUTO_MODE_ID,
    IntelligencePlan,
    MultiProviderLLMService,
    analyze_prompt_language,
)
from app.services.request_classifier import classify_request
from app.services.research_orchestrator import (
    ResearchOrchestrator,
    extract_first_url,
    should_run_research_pipeline,
)
from app.services.sarvam_client import SarvamClientService
from app.services.token_manager import (
    compute_token_budget,
    estimate_messages_tokens,
    estimate_tokens,
    trim_text_to_tokens,
)
from app.services.web_extractor import WebContentExtractor
from app.services.web_search import JinaSearchService

logger = logging.getLogger("aura.orchestrator")

_MENTION_ALIASES: dict[str, str] = {
    "aura": "conversational",
    "core": "conversational",
    "chat": "conversational",
    "conversational": "conversational",
    "research": "research",
    "web": "research",
    "docs": "document",
    "doc": "document",
    "document": "document",
    "code": "coding",
    "coding": "coding",
    "dev": "coding",
    "task": "productivity",
    "tasks": "productivity",
    "plan": "productivity",
    "productivity": "productivity",
}

_MENTION_PREFIX_RE = re.compile(r"^@([A-Za-z0-9_\-]+)\s+(.+)$", re.DOTALL)
_CODE_HINT_RE = re.compile(
    r"(```|def\s+\w+|class\s+\w+|function\s+\w+|const\s+\w+|SELECT\s+.+\s+FROM|"
    r"\b(python|javascript|typescript|react|html|css|fastapi|sql|bug|stack\s*trace|traceback|"
    r"refactor|regex|dockerfile|endpoint|compile|syntax\s+error)\b)",
    re.IGNORECASE,
)
_PRODUCTIVITY_HINT_RE = re.compile(
    r"(\b(todo|to-do|task|tasks|checklist|reminder|schedule|daily\s+briefing|daily\s+plan|"
    r"prioritize|action\s*items?|deadline|habit|calculate|compute|percent)\b|"
    r"\d+\s*%\s*of\s*\d+|\d+\s*[\+\-\*/]\s*\d+)",
    re.IGNORECASE,
)
_RESEARCH_HINT_RE = re.compile(
    r"\b(research|compare|comparison|trade-?off|analyze|analysis|pros\s+and\s+cons|"
    r"deep\s+dive|deep\s+research|benchmark|architecture\s+review|literature|evaluate|"
    r"latest|recent\s+developments?|search\s+(the\s+)?(web|internet)|summarize\s+this\s+website)\b",
    re.IGNORECASE,
)


def _derive_title(message: str) -> str:
    clean = " ".join(message.strip().split())
    if len(clean) <= 52:
        return clean or "New Conversation"
    clipped = clean[:52].rsplit(" ", 1)[0].strip()
    return f"{clipped or clean[:52]}..."


class AuraOrchestrator:
    """Coordinates intent routing, retrieval/summarization, web research, streaming, and SQLite persistence."""

    def __init__(
        self,
        *,
        settings: Settings,
        registry: AgentRegistry,
        groq: GroqClientService,
        sarvam: SarvamClientService | None = None,
        provider_router: MultiProviderLLMService | None = None,
        research_orchestrator: ResearchOrchestrator | None = None,
        image_manager: ImageGenerationManager | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.groq = groq
        self.sarvam = sarvam or SarvamClientService(settings)
        self.image_manager = image_manager or ImageGenerationManager(
            settings=settings,
            pollinations=PollinationsClientService(settings),
        )
        self.provider_router = provider_router or MultiProviderLLMService(
            settings=settings,
            groq=groq,
            sarvam=self.sarvam,
            pollinations=self.image_manager.pollinations,
        )
        if research_orchestrator is not None:
            self.research_orchestrator = research_orchestrator
        else:
            search_service = JinaSearchService(settings)
            extractor = WebContentExtractor(settings)
            self.research_orchestrator = ResearchOrchestrator(
                settings=settings,
                groq=groq,
                sarvam=self.sarvam,
                search_service=search_service,
                extractor=extractor,
                provider_router=self.provider_router,
            )

    async def route_turn(
        self,
        *,
        user_message: str,
        requested_agent: str,
        has_documents: bool,
        voice_mode: bool = False,
        fast_mode: bool = False,
    ) -> tuple[str, str | None, str, str, str]:
        """Resolve (primary_agent_id, collaborator_agent_id, routing_mode, routing_reason, cleaned_message)."""
        cleaned_message = user_message.strip()

        mention_match = _MENTION_PREFIX_RE.match(cleaned_message)
        if mention_match:
            alias = mention_match.group(1).lower()
            mapped = _MENTION_ALIASES.get(alias)
            if mapped and self.registry.get(mapped):
                cleaned_message = mention_match.group(2).strip()
                collaborator = "document" if has_documents and mapped != "document" else None
                return (
                    mapped,
                    collaborator,
                    "mention",
                    f"Direct @{alias} invocation",
                    cleaned_message,
                )

        if requested_agent and requested_agent != "auto" and self.registry.get(requested_agent):
            agent_def = self.registry.require(requested_agent).definition
            collaborator = "document" if has_documents and requested_agent != "document" else None
            return (
                requested_agent,
                collaborator,
                "manual",
                f"Selected {agent_def.name}",
                cleaned_message,
            )

        if has_documents:
            if _PRODUCTIVITY_HINT_RE.search(cleaned_message):
                return (
                    "productivity",
                    "document",
                    "collaborative",
                    "Document Analyst extracting findings for Productivity Planner",
                    cleaned_message,
                )
            if _CODE_HINT_RE.search(cleaned_message):
                return (
                    "coding",
                    "document",
                    "collaborative",
                    "Document Analyst providing file context to Coding Assistant",
                    cleaned_message,
                )
            return (
                "document",
                None,
                "auto",
                "Attached files detected — routed to Document Analyst",
                cleaned_message,
            )

        if not has_documents and extract_first_url(cleaned_message):
            return (
                "research",
                None,
                "auto",
                "Webpage URL detected — routed to Research Agent",
                cleaned_message,
            )

        fallback_id, fallback_reason = self._heuristic_route(cleaned_message)
        if fallback_id != "conversational":
            return fallback_id, None, "auto", fallback_reason, cleaned_message

        # Skip redundant LLM classification round-trip on concise fast conversational turns or LOW speed mode
        if (
            not voice_mode
            and not fast_mode
            and len(cleaned_message.split()) >= 6
            and self.groq.is_configured
            and self.provider_router.health.is_healthy("groq")
        ):
            llm_decision = await self._classify_with_groq(cleaned_message)
            if llm_decision is not None:
                return (*llm_decision, cleaned_message)

        return fallback_id, None, "auto", fallback_reason, cleaned_message

    async def _classify_with_groq(
        self, message: str
    ) -> tuple[str, str | None, str, str] | None:
        agents_summary = "\n".join(
            f"- {d.id}: {d.description}" for d in self.registry.list_definitions()
        )
        router_messages = [
            {
                "role": "system",
                "content": (
                    "You are AURA Core's intelligent task router. Delegate to a specialist whenever one fits:\n"
                    f"{agents_summary}\n\n"
                    "Routing rules (prefer specialists over conversational whenever applicable):\n"
                    "- coding: ANY request to write, debug, refactor, or explain programming code (Python, JS, React, HTML, CSS, SQL, APIs).\n"
                    "- research: ANY live web lookup, latest news/developments, webpage URL summary, company/product research, comparison, pros/cons, or deep analytical report.\n"
                    "- document: ANY request referencing uploaded PDFs, text files, summaries, or document extraction.\n"
                    "- productivity: ANY daily planning, task list, schedule, workflow, reminder, or math calculation.\n"
                    "- conversational: ONLY general chat, greetings, creative brainstorming, or questions outside the four specialists.\n\n"
                    "Return strict JSON: "
                    "{\"agent_id\": \"conversational|research|document|coding|productivity\", "
                    "\"collaborate_with\": null, "
                    "\"reason\": \"concise 5-10 word reason\"}."
                ),
            },
            {"role": "user", "content": trim_text_to_tokens(message, 380)},
        ]
        try:
            raw = await self.groq.complete_json(
                messages=router_messages,
                model=self.settings.router_groq_model,
                temperature=0.0,
                max_tokens=280,
            )
            parsed = json.loads(raw)
            agent_id = str(parsed.get("agent_id", "")).strip()
            collab = parsed.get("collaborate_with")
            reason = str(parsed.get("reason") or "Intent matched by AURA coordinator").strip()
            if self.registry.get(agent_id):
                valid_collab = (
                    collab
                    if isinstance(collab, str) and collab != agent_id and self.registry.get(collab)
                    else None
                )
                mode = "collaborative" if valid_collab else "auto"
                return agent_id, valid_collab, mode, reason
        except Exception as exc:
            logger.warning("LLM router fallback triggered: %s", sanitize_error_message(str(exc)))
            return None
        return None

    @staticmethod
    def _heuristic_route(message: str) -> tuple[str, str]:
        if extract_first_url(message):
            return "research", "Detected webpage URL for Research Agent"
        has_code_block_or_trace = bool(
            re.search(
                r"(```|def\s+\w+|class\s+\w+|function\s+\w+|stack\s*trace|traceback|syntax\s+error|debug\s+this)",
                message,
                re.IGNORECASE,
            )
        )
        has_live_or_compare_research = bool(
            re.search(
                r"\b(latest|recent\s+developments?|news|today(?:'s)?\s+(?:news|headlines|events|updates|weather|prices?)|"
                r"(?:happened|updates?|weather|prices?|scores?)\s+today|search\s+(the\s+)?(web|internet)|"
                r"deep\s+research|comprehensive\s+report|compare|comparison|versus|vs\.?|pros\s+and\s+cons)\b",
                message,
                re.IGNORECASE,
            )
        )
        if not has_code_block_or_trace and has_live_or_compare_research:
            return "research", "Detected live web research or comparative analysis intent"
        if _CODE_HINT_RE.search(message):
            return "coding", "Detected programming or technical debugging intent"
        if _PRODUCTIVITY_HINT_RE.search(message):
            return "productivity", "Detected task, schedule, or planning intent"
        if _RESEARCH_HINT_RE.search(message):
            return "research", "Detected comparative or live web research intent"
        return "conversational", "General conversational reasoning"

    async def _prepare_document_chunks(
        self,
        *,
        repo: AuraRepository,
        documents: list[dict[str, Any]],
        query: str,
        max_doc_tokens: int,
    ) -> AsyncIterator[tuple[str, Any]]:
        """Yield ('status', event) updates and finally ('chunks', selected_chunks)."""
        all_chunks: list[dict[str, Any]] = []
        for doc in documents:
            chunks = await repo.get_document_chunks(doc["id"])
            if not chunks and (doc.get("extracted_text") or "").strip():
                chunks = chunk_document(doc["extracted_text"])
                await repo.save_document_chunks(doc["id"], chunks)
            for ch in chunks:
                enriched = dict(ch)
                enriched["filename"] = doc["filename"]
                all_chunks.append(enriched)

        if not all_chunks:
            yield ("chunks", [])
            return

        total_tokens = sum(int(c.get("token_estimate") or estimate_tokens(c["content"])) for c in all_chunks)

        # Multi-batch summarization path when summarizing large documents (> budget)
        if is_summary_request(query) and total_tokens > max_doc_tokens and len(all_chunks) > 4:
            summarized_chunks: list[dict[str, Any]] = []
            for doc in documents:
                doc_chunks = [c for c in all_chunks if c.get("filename") == doc["filename"]]
                doc_tokens = sum(
                    int(c.get("token_estimate") or estimate_tokens(c["content"])) for c in doc_chunks
                )
                if doc_tokens <= max_doc_tokens // max(1, len(documents)):
                    summarized_chunks.extend(doc_chunks)
                    continue

                cached = (doc.get("summary") or "").strip()
                if cached:
                    summarized_chunks.append(
                        {
                            "filename": doc["filename"],
                            "page_label": "Full Document Summary",
                            "chunk_index": 0,
                            "content": cached,
                            "token_estimate": estimate_tokens(cached),
                        }
                    )
                    continue

                batches = batch_chunks_for_summary(doc_chunks, batch_token_limit=1500)
                if not self.groq.is_configured:
                    summarized_chunks.extend(
                        retrieve_relevant_chunks(query, doc_chunks, max_tokens=max_doc_tokens, top_k=5)
                    )
                    continue

                section_notes: list[str] = []
                # Cap batch count safely so very huge documents still finish quickly & predictably.
                for idx, batch in enumerate(batches[:8], start=1):
                    yield (
                        "status",
                        AgentEvent(
                            event="status",
                            data={
                                "stage": "processing_document",
                                "message": f"Summarizing {doc['filename']} (section {idx} of {min(len(batches), 8)})...",
                            },
                        ),
                    )
                    batch_body = "\n\n".join(
                        f"[{c.get('page_label', 'Section')}]\n{c['content']}" for c in batch
                    )
                    note = await self.groq.complete_text(
                        messages=[
                            {
                                "role": "system",
                                "content": (
                                    "Summarize the key facts, figures, decisions, and themes from this document section "
                                    "in concise bullet points (<= 110 words). Do not invent facts."
                                ),
                            },
                            {"role": "user", "content": batch_body},
                        ],
                        model=self.settings.router_groq_model,
                        temperature=0.15,
                        max_tokens=220,
                    )
                    if note.strip():
                        section_notes.append(f"Section {idx}:\n{note.strip()}")
                    if idx < min(len(batches), 8):
                        await asyncio.sleep(0.25)

                combined_summary = trim_text_to_tokens("\n\n".join(section_notes), max_doc_tokens)
                await repo.update_document_summary(doc["id"], combined_summary)
                summarized_chunks.append(
                    {
                        "filename": doc["filename"],
                        "page_label": f"Synthesized Overview ({len(doc_chunks)} chunks)",
                        "chunk_index": 0,
                        "content": combined_summary,
                        "token_estimate": estimate_tokens(combined_summary),
                    }
                )

            yield ("chunks", summarized_chunks)
            return

        # Retrieval-based QA path: pick only the highest-relevance chunks within budget
        if total_tokens > max_doc_tokens:
            yield (
                "status",
                AgentEvent(
                    event="status",
                    data={
                        "stage": "retrieving_document",
                        "message": f"Retrieving relevant excerpts across {len(all_chunks)} chunks...",
                    },
                ),
            )
        selected = retrieve_relevant_chunks(query, all_chunks, max_tokens=max_doc_tokens, top_k=5)
        yield ("chunks", selected)

    async def _run_collaborative_stage(
        self,
        *,
        plan: IntelligencePlan,
        cleaned_message: str,
        context: AgentContext,
    ) -> list[dict[str, str]]:
        """Execute Stage 1 cross-provider analysis when strategy requires C/D/E collaboration."""
        if plan.strategy in ("groq_only", "sarvam_only"):
            return [{"provider": plan.primary_provider, "model": plan.primary_model, "role": "primary"}]

        existing_notes = (context.collaborator_notes or "").strip()

        if plan.strategy == "parallel" and plan.secondary_provider and plan.secondary_model:
            p1_llm = self.provider_router.get_client(plan.primary_provider)
            p2_llm = self.provider_router.get_client(plan.secondary_provider)
            prompt_msgs = [
                {
                    "role": "system",
                    "content": (
                        "Provide a sharp, concise analytical perspective (bulleted key insights, risks, or code structure, <=260 words). "
                        "Avoid filler so a final synthesizer can merge insights cleanly."
                    ),
                },
                {"role": "user", "content": trim_text_to_tokens(cleaned_message, 600)},
            ]
            r1, r2 = await asyncio.gather(
                asyncio.wait_for(
                    p1_llm.complete_text(messages=prompt_msgs, model=plan.primary_model, temperature=0.3, max_tokens=500),
                    timeout=12.0,
                ),
                asyncio.wait_for(
                    p2_llm.complete_text(messages=prompt_msgs, model=plan.secondary_model, temperature=0.3, max_tokens=500),
                    timeout=12.0,
                ),
                return_exceptions=True,
            )
            notes_parts: list[str] = []
            used: list[dict[str, str]] = []
            if isinstance(r1, str) and r1.strip():
                notes_parts.append(f"[{plan.primary_provider.upper()} • {plan.primary_model}]:\n{r1.strip()}")
                used.append({"provider": plan.primary_provider, "model": plan.primary_model, "role": "parallel_analyst"})
            if isinstance(r2, str) and r2.strip():
                notes_parts.append(f"[{plan.secondary_provider.upper()} • {plan.secondary_model}]:\n{r2.strip()}")
                used.append({"provider": plan.secondary_provider, "model": plan.secondary_model, "role": "parallel_analyst"})

            if notes_parts:
                combined = (
                    "Two models analyzed this query in parallel. Synthesize ONE cohesive, non-repetitive final response "
                    "highlighting consensus, subtle trade-offs, and any unique strength from either perspective:\n\n"
                    + "\n\n".join(notes_parts)
                )
                context.collaborator_notes = f"{existing_notes}\n\n{combined}".strip() if existing_notes else combined
            if len(used) >= 1:
                used.append({"provider": plan.primary_provider, "model": plan.primary_model, "role": "final_synthesizer"})
                return used
            return [{"provider": plan.primary_provider, "model": plan.primary_model, "role": "primary"}]

        # Sequential collaboration: groq_then_sarvam (C) or sarvam_then_groq (D)
        if plan.secondary_provider and plan.secondary_model:
            sec_llm = self.provider_router.get_client(plan.secondary_provider)
            handoff_instruction = (
                "Interpret the user's non-English / multilingual requirements cleanly in concise structured English engineering points "
                "(preserving exact technical entities, edge cases, and intent in <=220 words)."
                if plan.strategy == "sarvam_then_groq"
                else (
                    "Produce a concise, rock-solid technical/reasoning skeleton (core facts, formulas, code steps, or structure in <=260 words) "
                    "so the delivery model can craft an accurate final explanation."
                )
            )
            try:
                sec_out = await asyncio.wait_for(
                    sec_llm.complete_text(
                        messages=[
                            {"role": "system", "content": handoff_instruction},
                            {"role": "user", "content": trim_text_to_tokens(cleaned_message, 650)},
                        ],
                        model=plan.secondary_model,
                        temperature=0.2,
                        max_tokens=500,
                    ),
                    timeout=10.0,
                )
                if sec_out and sec_out.strip():
                    bridge = (
                        f"Collaborating Provider Brief ({plan.secondary_provider.upper()} {plan.secondary_model} -> {plan.primary_provider.upper()} {plan.primary_model}):\n"
                        + sec_out.strip()
                    )
                    context.collaborator_notes = f"{existing_notes}\n\n{bridge}".strip() if existing_notes else bridge
                    return [
                        {"provider": plan.secondary_provider, "model": plan.secondary_model, "role": "pre_analyzer"},
                        {"provider": plan.primary_provider, "model": plan.primary_model, "role": "final_delivery"},
                    ]
            except Exception as exc:
                logger.warning(
                    "Collaborative pre-stage skipped (%s): %s",
                    plan.strategy,
                    sanitize_error_message(str(exc)),
                )
                self.provider_router.health.record_failure(plan.secondary_provider, error=str(exc))

        return [{"provider": plan.primary_provider, "model": plan.primary_model, "role": "primary"}]

    async def handle_chat_stream(
        self,
        *,
        repo: AuraRepository,
        user_id: str,
        conversation_id: str | None,
        user_message: str,
        requested_agent: str,
        requested_provider: str | None = None,
        requested_model: str | None = None,
        requested_speed_mode: str | None = None,
        document_ids: list[str],
        research_mode: str | None = None,
        voice_mode: bool = False,
        voice_language: str | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """Full end-to-end streaming orchestration with unified AURA AUTO routing and multi-provider collaboration."""
        started = time.perf_counter()
        budget = compute_token_budget(self.settings)

        self.provider_router.sync_clients(
            groq=self.groq,
            sarvam=self.sarvam,
            pollinations=self.image_manager.pollinations,
        )
        self.research_orchestrator.groq = self.groq
        self.research_orchestrator.sarvam = self.sarvam
        self.research_orchestrator.provider_router = self.provider_router

        async def _empty_docs() -> list[dict[str, Any]]:
            return []

        async def _empty_msgs() -> list[dict[str, Any]]:
            return []

        async def _none_conv() -> dict[str, Any] | None:
            return None

        t_db_init = time.perf_counter()
        existing_conv, explicit_attached_docs, conv_docs_prefetched, history = await asyncio.gather(
            repo.get_conversation(conversation_id, user_id=user_id) if conversation_id else _none_conv(),
            repo.get_documents_by_ids(document_ids, user_id=user_id) if document_ids else _empty_docs(),
            repo.list_documents(user_id=user_id, conversation_id=conversation_id)
            if (conversation_id and not document_ids)
            else _empty_docs(),
            repo.list_messages(conversation_id, user_id=user_id, limit=100) if conversation_id else _empty_msgs(),
        )
        attached_docs = list(explicit_attached_docs)
        if not attached_docs and conv_docs_prefetched:
            doc_ids = [d["id"] for d in conv_docs_prefetched if d.get("conversation_id") == conversation_id][:3]
            if doc_ids:
                attached_docs = await repo.get_documents_by_ids(doc_ids, user_id=user_id)
        db_init_ms = (time.perf_counter() - t_db_init) * 1000.0

        explicit_attached_images = [
            d for d in explicit_attached_docs if str(d.get("mime_type") or "").lower().startswith("image/")
        ]
        attached_images = [d for d in attached_docs if str(d.get("mime_type") or "").lower().startswith("image/")]
        text_docs = [d for d in attached_docs if d not in attached_images]

        normalized_research_mode = (research_mode or "").strip().lower() or None

        prior_image_ctx = await self.image_manager.find_latest_image_context(
            repo=repo,
            user_id=user_id,
            conversation_id=conversation_id,
            history=history,
            attached_docs=attached_images,
        )

        _lang_code, is_indic, _script = analyze_prompt_language(user_message, voice_language=voice_language)
        classification = classify_request(
            user_message,
            is_indian_language=is_indic,
            has_documents=bool(text_docs),
            attached_images=explicit_attached_images,
            has_prior_generated_image=prior_image_ctx is not None,
            research_mode=normalized_research_mode,
            explicit_agent=requested_agent,
        )

        if (
            not voice_mode
            and (requested_agent or "auto") in ("auto", "conversational", "")
            and classification.category in ("image_generation", "image_edit")
        ):
            edit_source = prior_image_ctx if classification.category == "image_edit" else None
            if classification.category == "image_edit" and explicit_attached_images:
                loaded_imgs = await self.image_manager.find_attached_images(attached_docs=explicit_attached_images)
                if loaded_imgs:
                    edit_source = loaded_imgs[0]
            async for ev in self.image_manager.stream_chat_image_generation(
                repo=repo,
                auth_repo=AuthRepository(repo.conn),
                user_id=user_id,
                conversation_id=conversation_id,
                prompt=classification.image_prompt,
                raw_user_message=user_message,
                width=classification.width,
                height=classification.height,
                source_image=edit_source,
            ):
                yield ev
            return

        if (
            not voice_mode
            and classification.category == "image_understanding"
            and (explicit_attached_images or prior_image_ctx is not None)
        ):
            try:
                loaded_vision_images = (
                    await self.image_manager.find_attached_images(attached_docs=explicit_attached_images)
                    if explicit_attached_images
                    else ([prior_image_ctx] if prior_image_ctx else [])
                )
            except AuraError as img_exc:
                yield AgentEvent(event="error", data={"code": img_exc.code, "message": img_exc.message})
                return

            effective_speed_mode = (
                normalize_speed_mode(requested_speed_mode)
                or normalize_speed_mode(requested_model)
                or (normalize_speed_mode(existing_conv.get("model")) if existing_conv else None)
                or SPEED_MODE_AUTO
            )
            preferred_vision_model: str | None = None
            req_m = (requested_model or "").strip()
            if req_m and normalize_speed_mode(req_m) is None:
                try:
                    if self.provider_router.resolve_provider_and_model(
                        requested_provider=requested_provider,
                        requested_model=req_m,
                    )[0] == "pollinations":
                        preferred_vision_model = req_m
                except Exception:
                    preferred_vision_model = None

            if not preferred_vision_model:
                vision_catalog = [
                    m for m in await self.provider_router.list_all_models(refresh=False, include_unavailable=False)
                    if m.get("provider") == "pollinations"
                ]
                vision_tier = "low" if effective_speed_mode == SPEED_MODE_AUTO else effective_speed_mode
                best_vision, _ = self.provider_router.manager.select_best_model(
                    vision_catalog,
                    speed_mode=vision_tier,
                    task_type="image_understanding",
                    requires_vision=True,
                )
                if best_vision:
                    preferred_vision_model = str(best_vision["id"])

            async for ev in self._handle_vision_turn(
                repo=repo,
                user_id=user_id,
                conversation_id=conversation_id,
                existing_conv=existing_conv,
                user_message=user_message,
                images=loaded_vision_images,
                history=history,
                vision_model=preferred_vision_model,
                speed_mode=effective_speed_mode,
                started=started,
            ):
                yield ev
            return

        attached_docs = text_docs
        is_fast_turn = (
            normalize_speed_mode(requested_speed_mode)
            or normalize_speed_mode(requested_model)
            or (normalize_speed_mode(existing_conv.get("model")) if existing_conv else None)
        ) == "low"
        primary_id, collab_id, routing_mode, routing_reason, cleaned_message = await self.route_turn(
            user_message=user_message,
            requested_agent=requested_agent,
            has_documents=bool(attached_docs),
            voice_mode=voice_mode,
            fast_mode=is_fast_turn,
        )
        if normalized_research_mode in {"web_search", "deep", "webpage", "comparison"}:
            primary_id = "research"
            collab_id = None
            routing_mode = "manual"
            routing_reason = f"Stage 7 Research mode: {normalized_research_mode}"

        est_tokens = estimate_tokens(cleaned_message) + sum(
            estimate_tokens(str(m.get("content") or "")) for m in history[-8:]
        ) + (len(attached_docs) * 650)

        plan = await self.provider_router.plan_execution(
            user_message=cleaned_message,
            requested_provider=requested_provider,
            requested_model=requested_model,
            requested_speed_mode=requested_speed_mode,
            conversation_model=existing_conv.get("model") if existing_conv else None,
            agent_id=primary_id,
            estimated_tokens=est_tokens,
            voice_mode=voice_mode,
            voice_language=voice_language,
            research_mode=normalized_research_mode,
            has_documents=bool(attached_docs),
            classification=classification,
        )

        effective_provider = plan.primary_provider
        effective_model = plan.primary_model
        stored_conv_model = plan.speed_mode if plan.mode == "auto" else plan.primary_model

        if existing_conv is not None and conversation_id:
            conv = existing_conv
            if stored_conv_model != conv["model"]:
                conv = await repo.update_conversation(conversation_id, user_id=user_id, model=stored_conv_model)
        else:
            conv = await repo.create_conversation(
                user_id=user_id,
                title=_derive_title(user_message),
                default_agent=requested_agent or "auto",
                model=stored_conv_model,
            )
            conversation_id = conv["id"]

        if conv["title"] == "New Conversation" and len(history) == 0:
            conv = await repo.update_conversation(conversation_id, user_id=user_id, title=_derive_title(user_message))

        primary_llm = self.provider_router.get_client(effective_provider)
        if self.groq.is_configured and self.provider_router.health.is_healthy("groq"):
            utility_llm = self.groq
        else:
            utility_llm = primary_llm

        productivity_items, preferences, raw_memories = await asyncio.gather(
            repo.list_productivity_items(user_id=user_id),
            repo.get_preferences(user_id=user_id),
            repo.list_memories(user_id=user_id, active_only=True),
        )
        active_memories = raw_memories if preferences.get("memory_enabled", True) else []

        await repo.add_message(
            user_id=user_id,
            conversation_id=conversation_id,
            role="user",
            content=user_message.strip(),
            metadata={"document_ids": [d["id"] for d in attached_docs]},
        )

        primary_agent = self.registry.require(primary_id)
        logger.info(
            "Routing turn | conv=%s | agent=%s | mode=%s | strategy=%s | provider=%s | model=%s | reason=%s",
            conversation_id,
            primary_agent.definition.id,
            plan.mode,
            plan.strategy,
            effective_provider,
            effective_model,
            plan.reason,
        )
        yield AgentEvent(
            event="routing",
            data={
                "conversation_id": conversation_id,
                "conversation_title": conv["title"],
                "agent_id": primary_agent.definition.id,
                "agent_name": primary_agent.definition.name,
                "accent_color": primary_agent.definition.accent_color,
                "collaborator_id": collab_id,
                "mode": routing_mode,
                "reason": routing_reason,
                "provider": effective_provider,
                "model": effective_model,
                "model_mode": plan.mode,
                "speed_mode": plan.speed_mode,
                "execution_strategy": plan.strategy,
                "strategy_reason": plan.reason,
                "detected_language": plan.detected_language,
                "collaborating_provider": plan.secondary_provider,
                "collaborating_model": plan.secondary_model,
            },
        )

        try:
            history_summary, recent_history, was_compacted = await prepare_conversation_history(
                conversation=conv,
                history=history,
                max_history_tokens=budget.max_history_tokens,
                groq=utility_llm,
                settings=self.settings,
                repo=repo,
                user_id=user_id,
            )

            selected_chunks: list[dict[str, Any]] = []
            if attached_docs:
                async for kind, payload_obj in self._prepare_document_chunks(
                    repo=repo,
                    documents=attached_docs,
                    query=cleaned_message,
                    max_doc_tokens=budget.max_doc_tokens,
                ):
                    if kind == "status":
                        yield payload_obj
                    elif kind == "chunks":
                        selected_chunks = payload_obj

            relevant_memories = (
                retrieve_relevant_memories(cleaned_message, active_memories, max_tokens=220, top_k=6)
                if preferences.get("memory_enabled", True) and active_memories
                else []
            )

            context = AgentContext(
                conversation_id=conversation_id,
                user_message=cleaned_message,
                user_id=user_id,
                history=recent_history,
                history_summary=history_summary,
                memories=relevant_memories,
                preferences=preferences,
                documents=attached_docs,
                document_chunks=selected_chunks,
                productivity_items=productivity_items,
                model=effective_model,
                routing_mode=routing_mode,
                routing_reason=routing_reason,
                max_input_tokens=budget.max_input_tokens,
                max_completion_tokens=budget.max_completion_tokens,
                max_doc_tokens=budget.max_doc_tokens,
                voice_mode=voice_mode,
                voice_language=voice_language,
            )

            if collab_id and self.registry.get(collab_id):
                collab_agent = self.registry.require(collab_id)
                yield AgentEvent(
                    event="status",
                    data={
                        "stage": "collaborating",
                        "agent_id": collab_id,
                        "message": f"{collab_agent.definition.name} analyzing context for {primary_agent.definition.name}...",
                    },
                )
                collab_chunks: list[str] = []
                collab_ctx = AgentContext(
                    conversation_id=conversation_id,
                    user_message=(
                        f"Prepare a concise structured brief for {primary_agent.definition.name} "
                        f"to help answer: {trim_text_to_tokens(cleaned_message, 320)}"
                    ),
                    history=[],
                    documents=attached_docs,
                    document_chunks=selected_chunks,
                    productivity_items=productivity_items,
                    model=effective_model,
                    routing_mode="collaborative",
                    max_input_tokens=min(2800, budget.max_input_tokens),
                    max_completion_tokens=min(550, budget.max_completion_tokens),
                    max_doc_tokens=min(1500, budget.max_doc_tokens),
                )
                async for ev in collab_agent.stream_execute(collab_ctx, primary_llm):
                    if ev.event == "token":
                        collab_chunks.append(ev.data["delta"])
                context.collaborator_notes = "".join(collab_chunks).strip()

            estimated_prompt_tokens = estimate_messages_tokens(primary_agent.build_messages(context))
            logger.info(
                "Token budget check | conv=%s | est_prompt=%d | max_completion=%d | tpm_limit=%d | compacted=%s | chunks=%d",
                conversation_id,
                estimated_prompt_tokens,
                budget.max_completion_tokens,
                budget.tpm_limit,
                was_compacted,
                len(selected_chunks),
            )

            full_text = ""
            prompt_tokens = 0
            completion_tokens = 0
            citations: list[dict[str, Any]] = []
            sub_questions: list[str] = []
            effective_research_mode: str | None = None
            research_report: dict[str, Any] | None = None
            fallback_used = False
            models_used: list[dict[str, str]] = [
                {"provider": effective_provider, "model": effective_model, "role": "primary"}
            ]

            use_research_pipeline = (
                primary_agent.definition.id == "research"
                and should_run_research_pipeline(
                    cleaned_message,
                    explicit_mode=normalized_research_mode,
                    search_configured=self.research_orchestrator.search_service.is_configured,
                )
            )

            if not use_research_pipeline and plan.strategy in ("groq_then_sarvam", "sarvam_then_groq", "parallel"):
                yield AgentEvent(
                    event="status",
                    data={
                        "stage": "collaborating",
                        "message": plan.reason or "Collaborating across Groq & Sarvam AI...",
                    },
                )
                models_used = await self._run_collaborative_stage(
                    plan=plan,
                    cleaned_message=cleaned_message,
                    context=context,
                )

            if use_research_pipeline:
                event_stream = self.research_orchestrator.execute_research(
                    repo=repo,
                    user_id=user_id,
                    query=cleaned_message,
                    explicit_mode=normalized_research_mode,
                    conversation_id=conversation_id,
                    provider="auto" if plan.mode == "auto" else effective_provider,
                    model=AUTO_MODE_ID if plan.mode == "auto" else effective_model,
                    history=recent_history,
                    history_summary=history_summary,
                    preferences=preferences,
                    memories=relevant_memories,
                    save_report=True,
                    extra_doc_chunks=selected_chunks,
                    existing_plan=plan,
                )
                async for event in event_stream:
                    if event.event == "_internal_complete":
                        full_text = str(event.data.get("full_text", ""))
                        prompt_tokens = int(event.data.get("prompt_tokens", 0))
                        completion_tokens = int(event.data.get("completion_tokens", 0))
                        citations = list(event.data.get("citations") or [])
                        sub_questions = list(event.data.get("sub_questions") or [])
                        effective_research_mode = event.data.get("research_mode")
                        research_report = event.data.get("research_report")
                        effective_provider = str(event.data.get("provider") or effective_provider)
                        effective_model = str(event.data.get("model") or effective_model)
                        fallback_used = bool(event.data.get("fallback_used", False))
                        if event.data.get("models_used"):
                            models_used = list(event.data["models_used"])
                    else:
                        yield event
            else:
                emitted_any_tokens = False
                stream_ttft_ms: int | None = None
                try:
                    async for event in primary_agent.stream_execute(context, primary_llm):
                        if event.event == "token" and event.data.get("delta"):
                            emitted_any_tokens = True
                        if event.event == "_internal_complete":
                            full_text = str(event.data.get("full_text", ""))
                            prompt_tokens = int(event.data.get("prompt_tokens", 0))
                            completion_tokens = int(event.data.get("completion_tokens", 0))
                            stream_ttft_ms = event.data.get("ttft_ms")
                        else:
                            yield event
                except AuraError as primary_exc:
                    self.provider_router.health.record_model_failure(
                        effective_model,
                        error=primary_exc.message,
                        hard_error=primary_exc.status_code in (401, 402),
                        provider=effective_provider,
                    )
                    live_catalog = await self.provider_router.list_all_models(refresh=False, include_unavailable=False)
                    fb = self.provider_router.get_auto_fallback(plan, effective_provider, catalog=live_catalog)
                    if emitted_any_tokens or fb is None:
                        raise
                    fb_provider, fb_model = fb
                    fallback_used = True
                    effective_provider = fb_provider
                    effective_model = fb_model
                    context.model = fb_model
                    models_used = [
                        {"provider": fb_provider, "model": fb_model, "role": "auto_fallback"}
                    ]
                    yield AgentEvent(
                        event="status",
                        data={
                            "stage": "fallback",
                            "message": f"Switching to {fb_model} ({fb_provider}) for seamless delivery...",
                        },
                    )
                    yield AgentEvent(
                        event="routing",
                        data={
                            "conversation_id": conversation_id,
                            "conversation_title": conv["title"],
                            "agent_id": primary_agent.definition.id,
                            "agent_name": primary_agent.definition.name,
                            "accent_color": primary_agent.definition.accent_color,
                            "collaborator_id": collab_id,
                            "mode": routing_mode,
                            "reason": routing_reason,
                            "provider": effective_provider,
                            "model": effective_model,
                            "model_mode": plan.mode,
                            "speed_mode": plan.speed_mode,
                            "execution_strategy": f"fallback_{effective_provider}",
                            "strategy_reason": f"Auto fallback after {plan.primary_provider} error ({primary_exc.code})",
                            "fallback_used": True,
                        },
                    )
                    fb_llm = self.provider_router.get_client(fb_provider)
                    async for event in primary_agent.stream_execute(context, fb_llm):
                        if event.event == "_internal_complete":
                            full_text = str(event.data.get("full_text", ""))
                            prompt_tokens = int(event.data.get("prompt_tokens", 0))
                            completion_tokens = int(event.data.get("completion_tokens", 0))
                            stream_ttft_ms = event.data.get("ttft_ms")
                        else:
                            yield event

            if use_research_pipeline and (research_report is not None or citations):
                yield AgentEvent(
                    event="artifact",
                    data={
                        "kind": "research_report",
                        "mode": effective_research_mode,
                        "sub_questions": sub_questions,
                        "citations": citations,
                        "report": research_report,
                    },
                )

            post_events = await primary_agent.post_process(
                full_text=full_text,
                context=context,
                groq=utility_llm,
                repo=repo,
            )
            for pe in post_events:
                yield pe

            if preferences.get("memory_enabled", True) and not voice_mode:
                try:
                    saved_memories = await asyncio.wait_for(
                        extract_and_store_memories(
                            user_id=user_id,
                            user_message=cleaned_message,
                            conversation_id=conversation_id,
                            groq=utility_llm,
                            settings=self.settings,
                            repo=repo,
                        ),
                        timeout=6.0,
                    )
                except asyncio.TimeoutError:
                    logger.debug("Memory extraction timed out after 6s; continuing stream completion")
                    saved_memories = []
                except Exception as mem_exc:
                    logger.debug("Memory extraction skipped: %s", sanitize_error_message(str(mem_exc)))
                    saved_memories = []
                if saved_memories:
                    yield AgentEvent(
                        event="artifact",
                        data={"kind": "memories", "items": saved_memories},
                    )

            latency_ms = int((time.perf_counter() - started) * 1000)
            logger.info(
                "perf | conv=%s | agent=%s | provider=%s | model=%s | strategy=%s | db_init_ms=%.1f | ttft_ms=%s | total_ms=%d | prompt_tok=%d | comp_tok=%d",
                conversation_id,
                primary_agent.definition.id,
                effective_provider,
                effective_model,
                plan.strategy,
                db_init_ms,
                locals().get("stream_ttft_ms"),
                latency_ms,
                prompt_tokens or estimated_prompt_tokens,
                completion_tokens,
            )
            self.provider_router.health.record_model_success(
                effective_model,
                latency_ms=latency_ms,
                ttft_ms=locals().get("stream_ttft_ms"),
                provider=effective_provider,
            )
            saved_msg = await repo.add_message(
                user_id=user_id,
                conversation_id=conversation_id,
                role="assistant",
                content=full_text,
                agent_id=primary_agent.definition.id,
                model=effective_model,
                metadata={
                    "agent_name": primary_agent.definition.name,
                    "provider": effective_provider,
                    "routing_mode": routing_mode,
                    "routing_reason": routing_reason,
                    "model_mode": plan.mode,
                    "speed_mode": plan.speed_mode,
                    "execution_strategy": plan.strategy,
                    "strategy_reason": plan.reason,
                    "models_used": models_used,
                    "fallback_used": fallback_used,
                    "detected_language": plan.detected_language,
                    "collaborator_id": collab_id,
                    "latency_ms": latency_ms,
                    "prompt_tokens": prompt_tokens or estimated_prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "chunks_used": len(selected_chunks),
                    "history_compacted": was_compacted,
                    "citations": citations,
                    "research_mode": effective_research_mode,
                    "sub_questions": sub_questions,
                    "research_report_id": research_report["id"] if research_report else None,
                },
            )
            run_res, usage_res = await asyncio.gather(
                repo.record_agent_run(
                    message_id=saved_msg["id"],
                    agent_id=primary_agent.definition.id,
                    routing_mode=routing_mode,
                    routing_reason=f"{routing_reason} [{plan.strategy}:{effective_model}]",
                    latency_ms=latency_ms,
                    prompt_tokens=prompt_tokens or estimated_prompt_tokens,
                    completion_tokens=completion_tokens,
                ),
                AuthRepository(repo.conn).log_ai_usage(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    agent_id=primary_agent.definition.id,
                    provider=effective_provider,
                    model=effective_model,
                    feature="research" if use_research_pipeline else "chat",
                    success=True,
                    latency_ms=latency_ms,
                    prompt_tokens=prompt_tokens or estimated_prompt_tokens,
                    completion_tokens=completion_tokens,
                ),
                return_exceptions=True,
            )
            if isinstance(run_res, BaseException):
                raise run_res
            if isinstance(usage_res, BaseException):
                logger.debug("AI usage log skipped: %s", sanitize_error_message(str(usage_res)))

            yield AgentEvent(
                event="done",
                data={
                    "conversation_id": conversation_id,
                    "conversation_title": conv["title"],
                    "message": saved_msg,
                    "routing": {
                        "agent_id": primary_agent.definition.id,
                        "agent_name": primary_agent.definition.name,
                        "provider": effective_provider,
                        "model": effective_model,
                        "model_mode": plan.mode,
                        "speed_mode": plan.speed_mode,
                        "execution_strategy": plan.strategy,
                        "strategy_reason": plan.reason,
                        "models_used": models_used,
                        "fallback_used": fallback_used,
                        "detected_language": plan.detected_language,
                    },
                    "usage": {
                        "latency_ms": latency_ms,
                        "prompt_tokens": prompt_tokens or estimated_prompt_tokens,
                        "completion_tokens": completion_tokens,
                    },
                },
            )

            if voice_mode and preferences.get("memory_enabled", True):
                async def _bg_memory_capture() -> None:
                    try:
                        await extract_and_store_memories(
                            user_id=user_id,
                            user_message=cleaned_message,
                            conversation_id=conversation_id,
                            groq=utility_llm,
                            settings=self.settings,
                            repo=repo,
                        )
                    except Exception as exc:
                        logger.debug("Background voice memory capture skipped: %s", sanitize_error_message(str(exc)))

                asyncio.create_task(_bg_memory_capture())
        except AuraError as exc:
            logger.warning("Agent error | conv=%s | code=%s | msg=%s", conversation_id, exc.code, exc.message)
            try:
                await AuthRepository(repo.conn).log_ai_usage(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    agent_id=primary_agent.definition.id,
                    provider=effective_provider,
                    model=effective_model,
                    feature="chat",
                    success=False,
                    error_code=exc.code,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
            except Exception:
                pass
            yield AgentEvent(event="error", data={"code": exc.code, "message": exc.message})
        except Exception as exc:
            safe_msg = sanitize_error_message(str(exc)) or "Streaming interrupted unexpectedly."
            logger.exception("Unexpected stream error | conv=%s | msg=%s", conversation_id, safe_msg)
            try:
                await AuthRepository(repo.conn).log_ai_usage(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    agent_id=primary_agent.definition.id,
                    provider=effective_provider,
                    model=effective_model,
                    feature="chat",
                    success=False,
                    error_code="STREAM_ERROR",
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
            except Exception:
                pass
            yield AgentEvent(
                event="error",
                data={"code": "STREAM_ERROR", "message": safe_msg},
            )

    async def _handle_vision_turn(
        self,
        *,
        repo: AuraRepository,
        user_id: str,
        conversation_id: str | None,
        existing_conv: dict[str, Any] | None,
        user_message: str,
        images: list[dict[str, Any]],
        history: list[dict[str, Any]] | None = None,
        vision_model: str | None = None,
        speed_mode: str = SPEED_MODE_AUTO,
        started: float,
    ) -> AsyncIterator[AgentEvent]:
        """Handle multi-image understanding (OCR, screenshots, objects, documents) via vision model."""
        if existing_conv is not None and conversation_id:
            conv = existing_conv
        else:
            conv = await repo.create_conversation(
                user_id=user_id,
                title=_derive_title(user_message),
                default_agent="conversational",
                model=speed_mode,
            )
            conversation_id = conv["id"]

        attachment_meta = [
            {
                "id": img.get("id"),
                "filename": img.get("filename") or "image",
                "mime_type": img.get("mime_type") or "image/png",
                "url": img.get("url"),
            }
            for img in images
            if img.get("url")
        ]
        user_meta: dict[str, Any] = {"type": "image_understanding"}
        if attachment_meta:
            user_meta["attachments"] = attachment_meta

        await repo.add_message(
            user_id=user_id,
            conversation_id=conversation_id,
            role="user",
            content=user_message.strip(),
            metadata=user_meta,
        )

        yield AgentEvent(
            event="routing",
            data={
                "conversation_id": conversation_id,
                "conversation_title": conv["title"],
                "agent_id": "conversational",
                "agent_name": "AURA",
                "accent_color": "var(--accent-cyan)",
                "provider": "pollinations",
                "model": vision_model or self.settings.pollinations_vision_model,
                "mode": "auto",
                "speed_mode": speed_mode,
                "task_type": "image_understanding",
            },
        )
        yield AgentEvent(
            event="status",
            data={"stage": "vision", "message": "Inspecting uploaded image details..."},
        )

        try:
            vision = await self.image_manager.pollinations.analyze_image(
                prompt=user_message.strip(),
                images=images,
                history=history or [],
                model=vision_model,
            )
            answer = vision["text"]
            for idx in range(0, len(answer), 24):
                yield AgentEvent(event="token", data={"delta": answer[idx : idx + 24]})

            latency_ms = int((time.perf_counter() - started) * 1000)
            logger.info(
                "perf | conv=%s | agent=conversational | provider=pollinations | model=%s | strategy=unified_vision | total_ms=%d | prompt_tok=%d | comp_tok=%d",
                conversation_id,
                vision["model"],
                latency_ms,
                int(vision.get("prompt_tokens") or 0),
                int(vision.get("completion_tokens") or 0),
            )
            self.provider_router.health.record_model_success(
                vision["model"],
                latency_ms=latency_ms,
                provider="pollinations",
            )
            saved_msg = await repo.add_message(
                user_id=user_id,
                conversation_id=conversation_id,
                role="assistant",
                content=answer,
                agent_id="conversational",
                model=vision["model"],
                metadata={
                    "agent_name": "AURA",
                    "provider": "pollinations",
                    "model_mode": "auto",
                    "speed_mode": speed_mode,
                    "execution_strategy": "unified_vision",
                    "latency_ms": latency_ms,
                    "prompt_tokens": vision["prompt_tokens"],
                    "completion_tokens": vision["completion_tokens"],
                },
            )
            try:
                await AuthRepository(repo.conn).log_ai_usage(
                    user_id=user_id,
                    conversation_id=conversation_id,
                    agent_id="conversational",
                    provider="pollinations",
                    model=vision["model"],
                    feature="vision",
                    success=True,
                    latency_ms=latency_ms,
                    prompt_tokens=vision["prompt_tokens"],
                    completion_tokens=vision["completion_tokens"],
                )
            except Exception:
                pass

            yield AgentEvent(
                event="done",
                data={
                    "conversation_id": conversation_id,
                    "conversation_title": conv["title"],
                    "message": saved_msg,
                    "routing": {
                        "agent_id": "conversational",
                        "agent_name": "AURA",
                        "provider": "pollinations",
                        "model": vision["model"],
                        "model_mode": "auto",
                        "speed_mode": speed_mode,
                        "execution_strategy": "unified_vision",
                    },
                    "usage": {
                        "latency_ms": latency_ms,
                        "prompt_tokens": vision["prompt_tokens"],
                        "completion_tokens": vision["completion_tokens"],
                    },
                },
            )
        except AuraError as exc:
            yield AgentEvent(event="error", data={"code": exc.code, "message": exc.message})
        except Exception as exc:
            yield AgentEvent(
                event="error",
                data={"code": "VISION_ERROR", "message": sanitize_error_message(str(exc)) or "Vision request failed."},
            )
