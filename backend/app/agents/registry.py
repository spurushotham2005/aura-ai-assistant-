"""Central registry for extensible AURA specialist agents."""

from __future__ import annotations

from app.agents.base import AgentDefinition, BaseAgent
from app.agents.coding import CodingAgent
from app.agents.conversational import ConversationalAgent
from app.agents.document import DocumentAgent
from app.agents.productivity import ProductivityAgent
from app.agents.research import ResearchAgent


class AgentRegistry:
    """Stores and resolves registered specialist agents."""

    def __init__(self) -> None:
        self._agents: dict[str, BaseAgent] = {}

    def register(self, agent: BaseAgent) -> None:
        self._agents[agent.definition.id] = agent

    def get(self, agent_id: str) -> BaseAgent | None:
        return self._agents.get(agent_id)

    def require(self, agent_id: str) -> BaseAgent:
        agent = self._agents.get(agent_id)
        if agent is None:
            raise KeyError(f"Unknown agent '{agent_id}'")
        return agent

    def list_definitions(self) -> list[AgentDefinition]:
        return [agent.definition for agent in self._agents.values()]

    @classmethod
    def create_default(cls) -> "AgentRegistry":
        registry = cls()
        registry.register(ConversationalAgent())
        registry.register(ResearchAgent())
        registry.register(DocumentAgent())
        registry.register(CodingAgent())
        registry.register(ProductivityAgent())
        return registry
