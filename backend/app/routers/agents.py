"""Agent catalog endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.agents.registry import AgentRegistry
from app.routers.deps import get_agent_registry
from app.schemas.chat import AgentInfo

router = APIRouter(prefix="/api/agents", tags=["agents"])


@router.get("", response_model=list[AgentInfo])
async def list_agents(
    registry: AgentRegistry = Depends(get_agent_registry),
) -> list[AgentInfo]:
    return [
        AgentInfo(
            id=d.id,
            name=d.name,
            short_name=d.short_name,
            tagline=d.tagline,
            description=d.description,
            accent_color=d.accent_color,
            icon=d.icon,
            capabilities=d.capabilities,
            starter_prompts=d.starter_prompts,
        )
        for d in registry.list_definitions()
    ]
