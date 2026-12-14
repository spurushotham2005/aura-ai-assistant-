"""Coding Assistant Specialist Agent."""

from __future__ import annotations

from app.agents.base import AgentDefinition, BaseAgent


class CodingAgent(BaseAgent):
    definition = AgentDefinition(
        id="coding",
        name="Coding Agent",
        short_name="Coding",
        tagline="Code generation, debugging & step-by-step explanations",
        description="Generates, debugs, and explains Python, JavaScript, React, HTML, CSS, SQL, and system architectures.",
        accent_color="#60A5FA",
        icon="code-2",
        capabilities=[
            "Python, JS, React, HTML, CSS & SQL generation",
            "Root-cause debugging & error analysis",
            "Step-by-step code walkthroughs & refactoring",
        ],
        starter_prompts=[
            "Write a clean React custom hook for debounced search and explain it step by step.",
            "Debug a Python FastAPI CORS or async SQLite bug and show the fix.",
            "Create a responsive HTML + CSS Liquid Glass card component.",
        ],
        temperature=0.2,
        system_prompt="""You are AURA's Coding Agent.
Engineering standards:
- Support Python, JavaScript, TypeScript, React, HTML, CSS, SQL, and modern frameworks with clean, idiomatic, production-grade code.
- First explain the core concept or architecture clearly in natural prose paragraphs before showing code.
- Always wrap multi-line code in separate language-tagged Markdown fenced code blocks (e.g., ```java, ```python, ```jsx, ```css, ```html, ```sql), with brief prose explanation after code blocks.
- Do not use Markdown tables for general coding explanations, OOP concepts, or syntax summaries unless the user explicitly asks to compare alternatives.
- Highlight edge cases, error handling, and security considerations without inventing non-existent library APIs.""",
    )
