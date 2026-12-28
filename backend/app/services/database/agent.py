"""Agent, AgentVoice, and AgentPersonality database repository (async)."""

import uuid
from typing import Any, cast

from fastapi import HTTPException
from sqlalchemy import asc, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlmodel import col, select

from app.core.logging import logger
from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.services.database.params import AgentCreateData, AgentUpdateData


def _agent_load_options() -> tuple[Any, Any]:
    """Return eager-load options for Agent relationships (deferred until query time)."""
    return (
        selectinload(cast(Any, Agent.agent_personality)),
        selectinload(cast(Any, Agent.voice)),
    )


def _check_owner(owner_id: int | None, resource_owner_id: int | None, entity: str, action: str) -> None:
    """Raise 403 when an owner-scoped operation targets another user's resource."""
    if owner_id is not None and resource_owner_id != owner_id:
        raise HTTPException(status_code=403, detail=f"You don't have permission to {action} this {entity}")


def _apply_agent_updates(agent: Agent, data: AgentUpdateData) -> None:
    """Apply non-None fields from AgentUpdateData onto an Agent ORM instance."""
    if data.voice_id is not None:
        agent.voice_id = data.voice_id
    elif data.clear_voice:
        agent.voice_id = None

    for field_name in (
        "name",
        "display_text_color",
        "avatar_gcs_uri",
        "objective",
        "instructions",
        "constraints",
        "context",
        "scenario_id",
        "agent_personality_id",
    ):
        value = getattr(data, field_name)
        if value is not None:
            setattr(agent, field_name, value)


class AgentRepository:
    """Async repository for Agent, AgentVoice, and AgentPersonality operations."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session

    async def _reload_agent(self, agent_id: str) -> Agent:
        """Reload an Agent with voice and personality relationships eagerly loaded."""
        statement = select(Agent).where(col(Agent.id) == agent_id).options(*_agent_load_options())
        result = await self._session.execute(statement)
        agent = result.scalars().first()
        assert agent is not None  # noqa: S101
        return agent

    # ========== AgentVoice Methods ==========

    async def get_all_agent_voices(self) -> list[AgentVoice]:
        """Get all agent voices ordered by name."""
        result = await self._session.execute(select(AgentVoice).order_by(asc(col(AgentVoice.voice_name))))
        return list(result.scalars().all())

    async def get_agent_voice_by_name(self, voice_name: str) -> AgentVoice | None:
        """Get an agent voice by name."""
        result = await self._session.execute(select(AgentVoice).where(col(AgentVoice.voice_name) == voice_name))
        return result.scalars().first()

    # ========== Agent Methods ==========

    async def create_agent(self, data: AgentCreateData) -> Agent:
        """Create a global or user-local agent, rejecting duplicate IDs with 409."""
        existing = await self._session.get(Agent, data.agent_id)
        if existing is not None:
            raise HTTPException(status_code=409, detail="Agent ID already exists")

        agent = Agent(
            id=data.agent_id,
            name=data.name,
            scenario_id=data.scenario_id,
            agent_personality_id=data.agent_personality_id,
            voice_id=data.voice_id,
            display_text_color=data.display_text_color,
            avatar_gcs_uri=data.avatar_gcs_uri,
            objective=data.objective,
            instructions=data.instructions,
            constraints=data.constraints,
            context=data.context,
            owner_id=data.owner_id,
        )
        self._session.add(agent)
        await self._session.flush()
        loaded = await self._reload_agent(data.agent_id)
        logger.info("agent_created", agent_id=data.agent_id, name=data.name, owner_id=data.owner_id)
        return loaded

    async def get_agent(self, agent_id: str) -> Agent | None:
        """Get an agent by ID with relationships loaded."""
        statement = select(Agent).where(col(Agent.id) == agent_id).options(*_agent_load_options())
        result = await self._session.execute(statement)
        return result.scalars().first()

    async def get_all_agents(self) -> list[Agent]:
        """Get all agents with relationships loaded."""
        statement = select(Agent).options(*_agent_load_options()).order_by(asc(col(Agent.created_at)))
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def get_agents_by_scenario(self, scenario_id: int) -> list[Agent]:
        """Get all agents belonging to a specific scenario."""
        statement = (
            select(Agent)
            .where(col(Agent.scenario_id) == scenario_id)
            .options(*_agent_load_options())
            .order_by(asc(col(Agent.created_at)))
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def update_agent(
        self,
        agent_id: str,
        data: AgentUpdateData,
        *,
        owner_id: int | None = None,
    ) -> Agent:
        """Update an agent with optional ownership enforcement."""
        agent = await self._session.get(Agent, agent_id)
        if not agent:
            raise HTTPException(status_code=404, detail="Agent not found")
        _check_owner(owner_id, agent.owner_id, "agent", "edit")

        _apply_agent_updates(agent, data)
        self._session.add(agent)
        await self._session.flush()
        loaded = await self._reload_agent(agent_id)
        logger.info("agent_updated", agent_id=agent_id, owner_id=owner_id)
        return loaded

    async def delete_agent(self, agent_id: str, *, owner_id: int | None = None) -> bool:
        """Delete an agent with optional ownership enforcement."""
        agent = await self._session.get(Agent, agent_id)
        if not agent:
            if owner_id is not None:
                raise HTTPException(status_code=404, detail="Agent not found")
            return False
        _check_owner(owner_id, agent.owner_id, "agent", "delete")

        await self._session.delete(agent)
        await self._session.flush()
        logger.info("agent_deleted", agent_id=agent_id, owner_id=owner_id)
        return True

    async def get_agents_for_user(self, user_id: int) -> list[Agent]:
        """Get all agents available to a user (global + user's local)."""
        statement = (
            select(Agent)
            .where(or_(col(Agent.owner_id).is_(None), col(Agent.owner_id) == user_id))
            .options(*_agent_load_options())
            .order_by(asc(col(Agent.created_at)))
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def get_user_local_agents(self, user_id: int) -> list[Agent]:
        """Get only a user's local agents."""
        statement = (
            select(Agent)
            .where(col(Agent.owner_id) == user_id)
            .options(*_agent_load_options())
            .order_by(asc(col(Agent.created_at)))
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def copy_agent_to_user(self, agent_id: str, user_id: int, target_scenario_id: int) -> Agent:
        """Copy an accessible agent to a user's local agents."""
        original = await self._session.get(Agent, agent_id)
        if not original:
            raise HTTPException(status_code=404, detail="Agent not found")
        if original.owner_id is not None and original.owner_id != user_id:
            raise HTTPException(status_code=403, detail="Access denied to this agent")

        new_agent_id = str(uuid.uuid4())
        new_agent = Agent(
            id=new_agent_id,
            name=f"{original.name} (Copy)",
            scenario_id=target_scenario_id,
            agent_personality_id=original.agent_personality_id,
            voice_id=original.voice_id,
            display_text_color=original.display_text_color,
            avatar_gcs_uri=original.avatar_gcs_uri or "",
            objective=original.objective,
            instructions=original.instructions,
            constraints=original.constraints,
            context=original.context,
            owner_id=user_id,
        )
        self._session.add(new_agent)
        await self._session.flush()
        loaded = await self._reload_agent(new_agent_id)
        logger.info("agent_copied_to_user", original_id=agent_id, new_id=new_agent_id, user_id=user_id)
        return loaded

    # ========== AgentPersonality Methods ==========

    async def create_agent_personality(
        self,
        name: str,
        personality_description: str,
        *,
        owner_id: int | None = None,
    ) -> AgentPersonality:
        """Create a global or user-local agent personality."""
        personality = AgentPersonality(
            name=name,
            personality_description=personality_description,
            owner_id=owner_id,
        )
        self._session.add(personality)
        await self._session.flush()
        await self._session.refresh(personality)
        logger.info("agent_personality_created", personality_id=personality.id, name=name, owner_id=owner_id)
        return personality

    async def get_agent_personality(self, personality_id: int) -> AgentPersonality | None:
        """Get an agent personality by ID."""
        return await self._session.get(AgentPersonality, personality_id)

    async def get_all_agent_personalities(self) -> list[AgentPersonality]:
        """Get all agent personalities ordered by creation timestamp."""
        result = await self._session.execute(select(AgentPersonality).order_by(asc(col(AgentPersonality.created_at))))
        return list(result.scalars().all())

    async def update_agent_personality(
        self,
        personality_id: int,
        name: str | None = None,
        personality_description: str | None = None,
        *,
        owner_id: int | None = None,
    ) -> AgentPersonality:
        """Update an agent personality with optional ownership enforcement."""
        personality = await self._session.get(AgentPersonality, personality_id)
        if not personality:
            raise HTTPException(status_code=404, detail="Agent personality not found")
        _check_owner(owner_id, personality.owner_id, "personality", "edit")

        if name is not None:
            personality.name = name
        if personality_description is not None:
            personality.personality_description = personality_description

        self._session.add(personality)
        await self._session.flush()
        await self._session.refresh(personality)
        logger.info("agent_personality_updated", personality_id=personality_id, owner_id=owner_id)
        return personality

    async def delete_agent_personality(self, personality_id: int, *, owner_id: int | None = None) -> bool:
        """Delete an agent personality with optional ownership enforcement."""
        personality = await self._session.get(AgentPersonality, personality_id)
        if not personality:
            if owner_id is not None:
                raise HTTPException(status_code=404, detail="Agent personality not found")
            return False
        _check_owner(owner_id, personality.owner_id, "personality", "delete")

        await self._session.delete(personality)
        await self._session.flush()
        logger.info("agent_personality_deleted", personality_id=personality_id, owner_id=owner_id)
        return True

    async def get_agent_personalities_for_user(self, user_id: int) -> list[AgentPersonality]:
        """Get all agent personalities available to a user (global + user's local)."""
        statement = (
            select(AgentPersonality)
            .where(or_(col(AgentPersonality.owner_id).is_(None), col(AgentPersonality.owner_id) == user_id))
            .order_by(asc(col(AgentPersonality.created_at)))
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def get_user_local_agent_personalities(self, user_id: int) -> list[AgentPersonality]:
        """Get only a user's local agent personalities."""
        statement = (
            select(AgentPersonality)
            .where(col(AgentPersonality.owner_id) == user_id)
            .order_by(asc(col(AgentPersonality.created_at)))
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def copy_agent_personality_to_user(self, personality_id: int, user_id: int) -> AgentPersonality:
        """Copy an accessible agent personality to a user's local personalities."""
        original = await self._session.get(AgentPersonality, personality_id)
        if not original:
            raise HTTPException(status_code=404, detail="Agent personality not found")
        if original.owner_id is not None and original.owner_id != user_id:
            raise HTTPException(status_code=403, detail="Access denied to this personality")

        new_personality = AgentPersonality(
            name=f"{original.name} (Copy)",
            personality_description=original.personality_description,
            owner_id=user_id,
        )
        self._session.add(new_personality)
        await self._session.flush()
        await self._session.refresh(new_personality)
        logger.info(
            "agent_personality_copied_to_user",
            original_id=personality_id,
            new_id=new_personality.id,
            user_id=user_id,
        )
        return new_personality
