"""Conversation history compaction and incremental summarization."""

from __future__ import annotations

import logging
from typing import Any

from app.core.config import Settings
from app.core.exceptions import sanitize_error_message
from app.db.repository import AuraRepository
from app.services.groq_client import GroqClientService
from app.services.token_manager import estimate_messages_tokens, estimate_tokens, trim_text_to_tokens

logger = logging.getLogger("aura.history")

RECENT_VERBATIM_MESSAGES = 6


async def prepare_conversation_history(
    *,
    conversation: dict[str, Any],
    history: list[dict[str, Any]],
    max_history_tokens: int,
    groq: GroqClientService,
    settings: Settings,
    repo: AuraRepository,
    user_id: str | None = None,
) -> tuple[str, list[dict[str, str]], bool]:
    """Return (older_summary, recent_messages_within_budget, was_compacted)."""
    clean_turns: list[dict[str, str]] = [
        {"role": m["role"], "content": (m.get("content") or "").strip()}
        for m in history
        if m.get("role") in ("user", "assistant") and (m.get("content") or "").strip()
    ]
    if not clean_turns:
        return "", [], False

    existing_summary = (conversation.get("summary") or "").strip()
    summarized_count = int(conversation.get("summarized_count") or 0)
    summarized_count = min(summarized_count, len(clean_turns))

    total_tokens = estimate_messages_tokens(clean_turns)
    # Fast path: short history fits comfortably without needing summarization.
    if len(clean_turns) <= RECENT_VERBATIM_MESSAGES and total_tokens <= max_history_tokens and not existing_summary:
        return "", clean_turns, False

    # Keep the latest RECENT_VERBATIM_MESSAGES turns verbatim (subject to token cap below).
    cutoff = max(0, len(clean_turns) - RECENT_VERBATIM_MESSAGES)
    recent_turns = clean_turns[cutoff:]

    # Summarize newly-aged messages beyond cutoff if not yet captured in conversation.summary.
    if cutoff > summarized_count:
        unsummarized_slice = clean_turns[summarized_count:cutoff]
        if unsummarized_slice:
            existing_summary = await _summarize_older_turns(
                prior_summary=existing_summary,
                older_turns=unsummarized_slice,
                groq=groq,
                settings=settings,
            )
            await repo.update_conversation_summary(
                conversation["id"],
                user_id=user_id or str(conversation.get("user_id") or ""),
                summary=existing_summary,
                summarized_count=cutoff,
            )
            logger.info(
                "Compacted conversation history | conv=%s | summarized_turns=%d",
                conversation["id"],
                cutoff,
            )

    summary_tokens = estimate_tokens(existing_summary) + 12 if existing_summary else 0
    remaining_for_recent = max(180, max_history_tokens - summary_tokens)

    # Fit recent turns newest-first within remaining_for_recent.
    selected_recent: list[dict[str, str]] = []
    used = 0
    for turn in reversed(recent_turns):
        t_tok = estimate_tokens(turn["content"]) + 6
        if used + t_tok <= remaining_for_recent:
            selected_recent.append(turn)
            used += t_tok
        elif not selected_recent:
            clipped = trim_text_to_tokens(turn["content"], remaining_for_recent - 10)
            selected_recent.append({"role": turn["role"], "content": clipped})
            break
        else:
            break

    selected_recent.reverse()
    was_compacted = bool(existing_summary) or len(selected_recent) < len(clean_turns)
    return existing_summary, selected_recent, was_compacted


async def _summarize_older_turns(
    *,
    prior_summary: str,
    older_turns: list[dict[str, str]],
    groq: GroqClientService,
    settings: Settings,
) -> str:
    """Summarize older messages concisely while preserving key facts, entities, and decisions."""
    transcript_lines = [
        f"{t['role'].upper()}: {trim_text_to_tokens(t['content'], 260)}"
        for t in older_turns
    ]
    transcript_text = trim_text_to_tokens("\n".join(transcript_lines), 1600)

    if groq.is_configured:
        prompt = [
            {
                "role": "system",
                "content": (
                    "Update this running conversation memory summary in <= 140 words. "
                    "Preserve user preferences, names, codenames, constraints, technical decisions, "
                    "and open action items. Omit filler and pleasantries."
                ),
            },
            {
                "role": "user",
                "content": (
                    (f"Previous summary:\n{prior_summary}\n\n" if prior_summary else "")
                    + f"Newer turns to fold in:\n{transcript_text}"
                ),
            },
        ]
        try:
            summary = await groq.complete_text(
                messages=prompt,
                model=settings.router_groq_model,
                temperature=0.1,
                max_tokens=260,
            )
            if summary.strip():
                return trim_text_to_tokens(summary.strip(), 240)
        except Exception as exc:
            logger.warning(
                "History summarization fell back to extractive summary: %s",
                sanitize_error_message(str(exc)),
            )

    # Deterministic fallback summary when offline or mocked
    combined = (f"{prior_summary}\n" if prior_summary else "") + " | ".join(
        f"{t['role']}: {t['content'][:120]}" for t in older_turns
    )
    return trim_text_to_tokens(combined, 220)
