"""Token estimation, TPM budget enforcement, and emergency prompt compaction for AURA AI."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings


def estimate_tokens(text: str) -> int:
    """Conservatively estimate LLM tokens (~3.2 chars/token) to stay safely under TPM limits."""
    if not text:
        return 0
    # Slightly conservative estimate prevents undercounting dense PDFs, numbers, and code.
    return max(1, (len(text) * 10 + 31) // 32)


def estimate_messages_tokens(messages: list[dict[str, str]]) -> int:
    """Estimate total prompt tokens across role/content message dicts including framing overhead."""
    total = 8
    for msg in messages:
        total += 6 + estimate_tokens(msg.get("content") or "")
    return total


@dataclass(frozen=True, slots=True)
class TokenBudget:
    """Safe input/output token caps derived from the configured Groq TPM limit."""

    tpm_limit: int
    safe_total_budget: int
    max_input_tokens: int
    max_completion_tokens: int
    max_doc_tokens: int
    max_history_tokens: int


def compute_token_budget(settings: Settings, *, requested_max_tokens: int | None = None) -> TokenBudget:
    """Calculate conservative per-request budgets safely below Groq TPM limits."""
    tpm = max(2000, settings.groq_tpm_limit)
    # Keep total request footprint safely below TPM (75% of TPM or explicit cap).
    safe_total = min(settings.safe_request_token_budget, int(tpm * 0.75))
    max_completion = min(
        requested_max_tokens or settings.default_max_completion_tokens,
        max(450, int(safe_total * 0.25)),
    )
    max_input = max(1200, safe_total - max_completion)
    max_doc = max(700, int(max_input * 0.48))
    max_history = max(450, int(max_input * 0.28))
    return TokenBudget(
        tpm_limit=tpm,
        safe_total_budget=safe_total,
        max_input_tokens=max_input,
        max_completion_tokens=max_completion,
        max_doc_tokens=max_doc,
        max_history_tokens=max_history,
    )


def trim_text_to_tokens(text: str, max_tokens: int, *, notice: str = "\n\n[Trimmed to fit token budget]") -> str:
    """Trim text cleanly to stay within a token cap."""
    if max_tokens <= 0:
        return ""
    if estimate_tokens(text) <= max_tokens:
        return text
    char_limit = max(80, int(max_tokens * 3.0) - len(notice))
    if len(text) <= char_limit:
        return text
    clipped = text[:char_limit].rsplit(" ", 1)[0].strip() or text[:char_limit]
    return f"{clipped}{notice}"


def compact_messages(messages: list[dict[str, str]], target_input_tokens: int) -> list[dict[str, str]]:
    """Shrink an oversized message list by dropping older turns and trimming document blocks."""
    if not messages:
        return []

    working = [dict(m) for m in messages]
    if estimate_messages_tokens(working) <= target_input_tokens:
        return working

    system_msg = working[0] if working[0].get("role") == "system" else None
    user_msg = working[-1] if working[-1].get("role") == "user" else None
    middle = working[1:-1] if (system_msg and user_msg and len(working) >= 2) else []

    # 1. Drop oldest middle turns first until within budget or only 2 recent turns left.
    while middle and estimate_messages_tokens(
        ([system_msg] if system_msg else []) + middle + ([user_msg] if user_msg else [])
    ) > target_input_tokens:
        middle.pop(0)

    assembled = ([system_msg] if system_msg else []) + middle + ([user_msg] if user_msg else [])
    if estimate_messages_tokens(assembled) <= target_input_tokens:
        return assembled

    # 2. Trim system prompt (document context / extra instructions) to make room.
    if system_msg:
        non_sys_tokens = estimate_messages_tokens(middle + ([user_msg] if user_msg else []))
        sys_budget = max(250, target_input_tokens - non_sys_tokens - 16)
        system_msg["content"] = trim_text_to_tokens(system_msg.get("content", ""), sys_budget)

    assembled = ([system_msg] if system_msg else []) + middle + ([user_msg] if user_msg else [])
    if estimate_messages_tokens(assembled) <= target_input_tokens:
        return assembled

    # 3. Last resort: drop remaining history and clamp user message if gigantic.
    minimal = ([system_msg] if system_msg else []) + ([user_msg] if user_msg else [])
    if user_msg and estimate_messages_tokens(minimal) > target_input_tokens:
        sys_tokens = estimate_tokens(system_msg.get("content", "")) if system_msg else 0
        user_budget = max(200, target_input_tokens - sys_tokens - 24)
        user_msg["content"] = trim_text_to_tokens(user_msg.get("content", ""), user_budget)
    return minimal
