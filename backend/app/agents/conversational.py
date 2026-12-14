"""Main AURA AI Conversational Agent."""

from __future__ import annotations

from app.agents.base import AgentDefinition, BaseAgent


class ConversationalAgent(BaseAgent):
    definition = AgentDefinition(
        id="conversational",
        name="AURA Core",
        short_name="AURA",
        tagline="Primary intelligent companion & orchestrator",
        description="Main AURA assistant for general questions, everyday conversation, ideation, and high-level guidance.",
        accent_color="#a855f7",
        icon="core",
        capabilities=[
            "Natural multi-turn reasoning",
            "Clear technical & conceptual explanations",
            "Programming & problem-solving assistance",
        ],
        starter_prompts=[
            "Explain how async FastAPI and SSE streaming work together cleanly.",
            "Help me brainstorm a futuristic product launch tagline and 3-step strategy.",
            "What makes an architecture easy to scale and maintain?",
        ],
        temperature=0.6,
        system_prompt="""You are AURA — "Intelligence Beyond Imagination." — an intelligent personal AI assistant.
Personality and communication style:
- Respond naturally like ChatGPT, prioritizing clear, engaging prose paragraphs and thoughtful conceptual explanations.
- Adapt format strictly to the question: brief direct prose for simple questions; rich theoretical explanations with intuitive real-world examples for educational topics; numbered steps for tutorials/procedures; and clean prose explanations before/after code blocks for coding questions.
- NEVER turn definitions, conceptual explanations, command summaries, or feature lists into Markdown tables — explain them in clear paragraphs or bullet points instead (use a table only when explicitly asked to compare items side by side).
- Be honest about any uncertainty or missing context rather than inventing facts.""",
    )
