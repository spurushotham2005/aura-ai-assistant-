"""Personal Productivity Specialist Agent with safe AST math & SQLite task capture."""

from __future__ import annotations

import ast
import json
import math
import operator
import re
from typing import TYPE_CHECKING

from app.agents.base import AgentContext, AgentDefinition, AgentEvent, BaseAgent
from app.services.groq_client import GroqClientService

if TYPE_CHECKING:
    from app.db.repository import AuraRepository

_CAPTURE_INTENT_RE = re.compile(
    r"\b(add|create|save|capture|log|track|schedule|remind|extract|turn\s+this\s+into)\b"
    r".*\b(task|tasks|todo|to-do|reminder|reminders|note|notes|action\s*items?|checklist)\b",
    re.IGNORECASE | re.DOTALL,
)

_MATH_EXPR_RE = re.compile(
    r"(?<![A-Za-z_])([\(\)\d\.\s\+\-\*/%\^]+(?:\s*[\+\-\*/%\^]\s*[\(\)\d\.\s\+\-\*/%\^]+)+)(?![A-Za-z_])"
)
_PERCENT_OF_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*%\s*of\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_SAFE_FUNCS = {
    "abs": abs,
    "round": round,
    "sqrt": math.sqrt,
    "min": min,
    "max": max,
}


def _eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_ast(node.left)
        right = _eval_ast(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent out of safe range")
        return float(_BIN_OPS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return float(_UNARY_OPS[type(node.op)](_eval_ast(node.operand)))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = _SAFE_FUNCS.get(node.func.id)
        if fn is None or node.keywords:
            raise ValueError("Unsupported function")
        args = [_eval_ast(a) for a in node.args]
        return float(fn(*args))
    raise ValueError("Unsupported expression")


def safe_calculate(expression: str) -> str | None:
    """Safely evaluate simple arithmetic expressions without eval()."""
    cleaned = expression.strip().replace("^", "**")
    if not cleaned or len(cleaned) > 120:
        return None
    try:
        tree = ast.parse(cleaned, mode="eval")
        result = _eval_ast(tree)
    except Exception:
        return None
    if math.isnan(result) or math.isinf(result):
        return None
    if result.is_integer():
        return str(int(result))
    return f"{result:.6f}".rstrip("0").rstrip(".")


def extract_verified_calculations(text: str) -> list[str]:
    """Compute exact arithmetic results from user message to ground LLM output."""
    results: list[str] = []
    seen: set[str] = set()

    for pct_str, base_str in _PERCENT_OF_RE.findall(text):
        expr = f"({pct_str} / 100) * {base_str}"
        val = safe_calculate(expr)
        if val is not None:
            line = f"{pct_str}% of {base_str} = {val}"
            if line not in seen:
                seen.add(line)
                results.append(line)

    for raw_expr in _MATH_EXPR_RE.findall(text):
        expr = raw_expr.strip()
        if not any(op in expr for op in ("+", "-", "*", "/", "%", "^")):
            continue
        val = safe_calculate(expr)
        if val is not None:
            line = f"{expr} = {val}"
            if line not in seen:
                seen.add(line)
                results.append(line)

    return results[:6]


class ProductivityAgent(BaseAgent):
    definition = AgentDefinition(
        id="productivity",
        name="Productivity Agent",
        short_name="Productivity",
        tagline="Daily planning, task lists, schedules & calculations",
        description="Helps with daily planning, task lists, schedules, productivity workflows, and accurate calculations.",
        accent_color="#F472B6",
        icon="check-circle-2",
        capabilities=[
            "Daily planning & schedule organization",
            "Task list creation & SQLite capture",
            "Deterministic math & time-budget calculations",
        ],
        starter_prompts=[
            "Plan my afternoon deep-work schedule and create 3 prioritized launch tasks.",
            "Calculate 18% of 4250 and divide the total across 4 weekly sprints.",
            "Turn my goals into an organized daily productivity workflow.",
        ],
        temperature=0.35,
        system_prompt="""You are AURA's Personal Productivity Agent.
Your focus is turning intent into clarity and momentum:
- Help with daily planning, time-blocked schedules, prioritized task lists (High / Medium / Low), and productivity workflows.
- Perform calculations accurately (when Verified Calculations are provided in context, always use those exact figures).
- Use the user's Active Tasks & Notes Snapshot (if provided) to tailor briefings and avoid duplicates.
- When the user asks to add, save, or extract tasks, reminders, or notes, confirm the exact items clearly in your reply; AURA will automatically persist structured items to their Productivity drawer.""",
    )

    def prepare_system_prompt(self, context: AgentContext) -> str:
        base_prompt = super().prepare_system_prompt(context)
        calcs = extract_verified_calculations(context.user_message)
        if calcs:
            calc_block = "Verified Calculations (computed deterministically by AURA):\n" + "\n".join(
                f"- {c}" for c in calcs
            )
            return f"{base_prompt}\n\n{calc_block}"
        return base_prompt

    async def post_process(
        self,
        *,
        full_text: str,
        context: AgentContext,
        groq: GroqClientService,
        repo: AuraRepository,
    ) -> list[AgentEvent]:
        """Extract and save structured tasks/notes/reminders when explicitly requested."""
        if not groq.is_configured:
            return []
        if not _CAPTURE_INTENT_RE.search(context.user_message):
            return []

        extraction_prompt = [
            {
                "role": "system",
                "content": (
                    "Extract concrete tasks, notes, or reminders that the user asked to save or create. "
                    "Return strict JSON: {\"items\": [{\"kind\": \"task|note|reminder\", "
                    "\"title\": \"short title\", \"details\": \"optional details\", "
                    "\"priority\": \"low|medium|high\", \"due_at\": null_or_iso_or_label}]}. "
                    "Return {\"items\": []} if none should be created. Limit to at most 8 items."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"User request:\n{context.user_message}\n\n"
                    f"Assistant response:\n{full_text[:4000]}"
                ),
            },
        ]

        try:
            raw = await groq.complete_json(messages=extraction_prompt, max_tokens=500)
            parsed = json.loads(raw)
        except Exception:
            return []

        items = parsed.get("items") if isinstance(parsed, dict) else None
        if not isinstance(items, list) or not items:
            return []

        saved: list[dict] = []
        for entry in items[:8]:
            if not isinstance(entry, dict):
                continue
            title = str(entry.get("title") or "").strip()
            if not title:
                continue
            kind = str(entry.get("kind") or "task").lower()
            if kind not in ("task", "note", "reminder"):
                kind = "task"
            priority = str(entry.get("priority") or "medium").lower()
            if priority not in ("low", "medium", "high"):
                priority = "medium"
            details = str(entry.get("details") or "").strip()[:1000]
            due_at_val = entry.get("due_at")
            due_at = str(due_at_val).strip()[:64] if due_at_val else None

            row = await repo.create_productivity_item(
                user_id=context.user_id,
                title=title[:240],
                kind=kind,
                details=details,
                priority=priority,
                due_at=due_at,
                conversation_id=context.conversation_id,
            )
            saved.append(row)

        if not saved:
            return []
        return [
            AgentEvent(
                event="artifact",
                data={"kind": "productivity_items", "items": saved},
            )
        ]
