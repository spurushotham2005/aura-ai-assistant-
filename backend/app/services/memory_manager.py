"""Long-term AI memory extraction, sensitive-data filtering, and relevance retrieval."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.core.config import Settings
from app.core.exceptions import sanitize_error_message
from app.db.repository import AuraRepository
from app.services.groq_client import GroqClientService
from app.services.token_manager import estimate_tokens, trim_text_to_tokens

logger = logging.getLogger("aura.memory")

VALID_CATEGORIES = ("Preferences", "Projects", "Goals", "General Context")

_SENSITIVE_PATTERNS = [
    re.compile(r"\bgsk_[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(password|passcode|pin\s*code|api[_\s-]*key|secret[_\s-]*key|access[_\s-]*token)\b\s*[:=]", re.IGNORECASE),
    re.compile(r"\bmy\s+(password|passcode|pin|api\s*key|secret\s*key|credit\s*card|ssn)\s+is\b", re.IGNORECASE),
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # SSN pattern
    re.compile(r"\b(?:\d[ -]?){13,16}\b"),  # Card-like 13-16 digit sequence
    re.compile(r"://[^/\s:@]+:[^/\s:@]+@"),  # URLs containing embedded passwords
]

_DO_NOT_REMEMBER_RE = re.compile(
    r"\b(do\s+not\s+remember|don'?t\s+remember|never\s+remember|avoid\s+remembering|"
    r"don'?t\s+save|do\s+not\s+save|forget\s+this|off\s+the\s+record)\b",
    re.IGNORECASE,
)

_MEMORY_TRIGGER_RE = re.compile(
    r"\b(remember|don'?t\s+forget|keep\s+in\s+mind|i\s+prefer|i\s+like|my\s+favorite|call\s+me|"
    r"my\s+name\s+is|i'?m\s+working\s+on|i\s+am\s+working\s+on|i'?m\s+building|i\s+am\s+building|"
    r"we'?re\s+building|my\s+project|our\s+project|my\s+goal|my\s+role|i\s+work\s+as|"
    r"i\s+usually\s+use|i\s+use|my\s+stack|always\s+respond|explain\s+things)\b",
    re.IGNORECASE,
)

_WORD_RE = re.compile(r"[a-z0-9]{2,}")


def contains_sensitive_info(text: str) -> bool:
    """Detect passwords, API keys, tokens, SSNs, or card numbers that must never be stored in memory."""
    if not text:
        return False
    return any(pattern.search(text) for pattern in _SENSITIVE_PATTERNS)


def retrieve_relevant_memories(
    query: str,
    memories: list[dict[str, Any]],
    *,
    max_tokens: int = 240,
    top_k: int = 6,
) -> list[dict[str, Any]]:
    """Select relevant active memories fitted cleanly within a small token budget."""
    active = [m for m in memories if m.get("is_active", True)]
    if not active or max_tokens <= 0:
        return []

    query_words = set(_WORD_RE.findall((query or "").lower()))
    scored: list[tuple[float, int, dict[str, Any]]] = []

    for idx, mem in enumerate(active):
        mem_words = set(_WORD_RE.findall((mem.get("content") or "").lower()))
        overlap = len(query_words & mem_words)
        importance = int(mem.get("importance") or 1)
        cat_bonus = 1.2 if mem.get("category") in ("Preferences", "Projects") else 0.4
        score = (overlap * 3.0) + (importance * 0.9) + cat_bonus
        scored.append((score, idx, mem))

    scored.sort(key=lambda item: (-item[0], item[1]))

    chosen: list[dict[str, Any]] = []
    used = 0
    for _score, _idx, mem in scored:
        if len(chosen) >= top_k:
            break
        tok = estimate_tokens(f"[{mem['category']}] {mem['content']}") + 4
        if used + tok <= max_tokens:
            chosen.append(mem)
            used += tok
        elif not chosen:
            trimmed = dict(mem)
            trimmed["content"] = trim_text_to_tokens(mem["content"], max_tokens - 12)
            chosen.append(trimmed)
            break

    return chosen


def _is_duplicate_memory(candidate: str, existing: list[dict[str, Any]]) -> bool:
    cand_lower = candidate.strip().lower()
    cand_words = set(_WORD_RE.findall(cand_lower))
    for item in existing:
        ex_lower = (item.get("content") or "").strip().lower()
        if cand_lower == ex_lower or cand_lower in ex_lower or ex_lower in cand_lower:
            return True
        ex_words = set(_WORD_RE.findall(ex_lower))
        if cand_words and ex_words:
            jaccard = len(cand_words & ex_words) / len(cand_words | ex_words)
            if jaccard >= 0.72:
                return True
    return False


async def extract_and_store_memories(
    *,
    user_id: str,
    user_message: str,
    conversation_id: str,
    groq: GroqClientService,
    settings: Settings,
    repo: AuraRepository,
) -> list[dict[str, Any]]:
    """Extract durable, non-sensitive facts from a user turn while honoring privacy opt-outs."""
    if _DO_NOT_REMEMBER_RE.search(user_message):
        logger.info("Skipped automatic memory capture per explicit user request.")
        return []
    if not _MEMORY_TRIGGER_RE.search(user_message):
        return []
    if contains_sensitive_info(user_message):
        logger.info("Skipped automatic memory capture because sensitive data pattern matched.")
        return []
    if not groq.is_configured:
        return []

    existing = await repo.list_memories(user_id=user_id)
    prompt = [
        {
            "role": "system",
            "content": (
                "Extract ONLY durable personal facts, preferences, ongoing projects, or goals from the user message. "
                "NEVER extract passwords, API keys, secrets, tokens, phone numbers, addresses, or financial info. "
                "Return strict JSON: {\"memories\": [{\"category\": \"Preferences|Projects|Goals|General Context\", "
                "\"content\": \"concise third-person or factual note\", \"importance\": 1_to_5}]}. "
                "Return {\"memories\": []} if nothing durable should be saved. Max 3 items."
            ),
        },
        {"role": "user", "content": trim_text_to_tokens(user_message, 380)},
    ]

    try:
        raw = await groq.complete_json(
            messages=prompt,
            model=settings.router_groq_model,
            temperature=0.0,
            max_tokens=260,
        )
        parsed = json.loads(raw)
    except Exception as exc:
        logger.warning("Memory extraction skipped: %s", sanitize_error_message(str(exc)))
        return []

    candidates = parsed.get("memories") if isinstance(parsed, dict) else None
    if not isinstance(candidates, list) or not candidates:
        return []

    saved: list[dict[str, Any]] = []
    for entry in candidates[:3]:
        if not isinstance(entry, dict):
            continue
        content = str(entry.get("content") or "").strip()
        if len(content) < 4 or contains_sensitive_info(content):
            continue
        category = str(entry.get("category") or "General Context").strip()
        if category not in VALID_CATEGORIES:
            category = "General Context"
        importance = entry.get("importance", 3)
        try:
            imp_int = max(1, min(5, int(importance)))
        except (TypeError, ValueError):
            imp_int = 3

        if _is_duplicate_memory(content, existing + saved):
            continue

        row = await repo.create_memory(
            user_id=user_id,
            category=category,
            content=content[:500],
            source_conversation_id=conversation_id,
            importance=imp_int,
            is_active=True,
        )
        saved.append(row)

    if saved:
        logger.info("Stored %d long-term memory item(s) | conv=%s", len(saved), conversation_id)
    return saved
