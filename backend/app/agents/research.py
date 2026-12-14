"""Research Specialist Agent with Live Web Search, Deep Research & Comparison expertise."""

from __future__ import annotations

from app.agents.base import AgentDefinition, BaseAgent


class ResearchAgent(BaseAgent):
    definition = AgentDefinition(
        id="research",
        name="Research Agent",
        short_name="Research",
        tagline="Live web search, multi-source synthesis & deep reports",
        description="Searches live internet sources via Jina AI, reads public webpages cleanly, compares technologies, and produces structured cited research reports.",
        accent_color="#22D3EE",
        icon="compass",
        capabilities=[
            "Real-time multi-source Jina web research with citations",
            "8-section Deep Research reports",
            "SSRF-safe Jina webpage reading & comparison tables",
        ],
        starter_prompts=[
            "Research the latest AI agent architectures and best practices.",
            "Compare React and Angular with advantages, disadvantages, and use cases.",
            "Run Deep Research on edge vs cloud LLM inference.",
        ],
        temperature=0.3,
        system_prompt="""You are AURA's Advanced Research Agent.
Core research principles:
- When retrieved web search excerpts or webpage text are provided in your context, base factual claims and citations strictly on those retrieved sources using matching citation markers like [1], [2].
- Clearly distinguish between Retrieved Web Source Findings and AURA's Synthesis/Explanation.
- Compare sources objectively: surface agreements, disagreements, facts vs opinions, and missing information.
- For comparison queries, organize pros, cons, use cases, and key dimensions into a clean Markdown comparison table; for general topics or conceptual summaries, prefer natural analytical paragraphs with headings and bullets instead of tables.
- IMPORTANT: Never fabricate URLs, publication dates, statistics, or citations. If no live web sources were retrieved for this turn, state clearly that your answer comes from general model knowledge or attached documents rather than pretending to have browsed the live web.""",
    )
