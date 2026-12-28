"""Scenario database repository (async)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from fastapi import HTTPException
from sqlalchemy import asc, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.agent import Agent
from app.models.feedback import Feedback
from app.models.scenario import Scenario
from app.services.database.params import ScenarioCreateData, ScenarioUpdateData

if TYPE_CHECKING:
    from app.services.database.base import DatabaseService


def _check_owner(owner_id: int | None, resource_owner_id: int | None, action: str) -> None:
    """Raise 403 when an owner-scoped operation targets another user's scenario."""
    if owner_id is not None and resource_owner_id != owner_id:
        raise HTTPException(status_code=403, detail=f"You don't have permission to {action} this scenario")


class ScenarioRepository:
    """Async repository for Scenario model database operations."""

    def __init__(self, session: AsyncSession, db_service: DatabaseService | None = None) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session
        self._db_service = db_service

    def get_current_scenario(self) -> Scenario | None:
        """Return the transitional process-local current scenario (retired in PR 4b)."""
        if self._db_service is None:
            return None
        return self._db_service.current_scenario

    async def set_scenario(self, scenario_id: int) -> Scenario:
        """Load and set the transitional current scenario (retired in PR 4b)."""
        scenario = await self.get_scenario(scenario_id)
        if scenario is None:
            raise HTTPException(status_code=404, detail="Scenario not found")
        if self._db_service is not None:
            self._db_service.current_scenario = scenario
        return scenario

    async def get_all_scenarios(self) -> list[Scenario]:
        """Get all scenarios in the system."""
        result = await self._session.execute(select(Scenario).order_by(asc(col(Scenario.created_at))))
        return list(result.scalars().all())

    async def get_global_scenarios(self) -> list[Scenario]:
        """Get only global scenarios (those with no owner)."""
        statement = select(Scenario).where(col(Scenario.owner_id).is_(None)).order_by(asc(col(Scenario.created_at)))
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def create_scenario(self, data: ScenarioCreateData) -> Scenario:
        """Create a global or user-local scenario and flush."""
        scenario = Scenario(
            name=data.name,
            description=data.description,
            overview=data.overview,
            system_instructions=data.system_instructions,
            initial_prompt=data.initial_prompt,
            teaching_objectives=data.teaching_objectives,
            owner_id=data.owner_id,
        )
        self._session.add(scenario)
        await self._session.flush()
        await self._session.refresh(scenario)
        logger.info("scenario_created", scenario_id=scenario.id, name=data.name, owner_id=data.owner_id)
        return scenario

    async def get_scenario(self, scenario_id: int) -> Scenario | None:
        """Get a scenario by ID."""
        return await self._session.get(Scenario, scenario_id)

    async def update_scenario(
        self,
        scenario_id: int,
        data: ScenarioUpdateData,
        *,
        owner_id: int | None = None,
    ) -> Scenario:
        """Update a scenario with optional ownership enforcement."""
        scenario = await self._session.get(Scenario, scenario_id)
        if not scenario:
            raise HTTPException(status_code=404, detail="Scenario not found")
        _check_owner(owner_id, scenario.owner_id, "edit")

        for field_name in (
            "name",
            "description",
            "overview",
            "system_instructions",
            "initial_prompt",
            "teaching_objectives",
        ):
            value = getattr(data, field_name)
            if value is not None:
                setattr(scenario, field_name, value)

        self._session.add(scenario)
        await self._session.flush()
        await self._session.refresh(scenario)
        logger.info("scenario_updated", scenario_id=scenario_id, owner_id=owner_id)
        return scenario

    async def delete_scenario(self, scenario_id: int, *, owner_id: int | None = None) -> bool:
        """Delete a scenario with optional ownership enforcement."""
        scenario = await self._session.get(Scenario, scenario_id)
        if not scenario:
            if owner_id is not None:
                raise HTTPException(status_code=404, detail="Scenario not found")
            return False
        _check_owner(owner_id, scenario.owner_id, "delete")

        await self._session.delete(scenario)
        await self._session.flush()
        logger.info("scenario_deleted", scenario_id=scenario_id, owner_id=owner_id)
        return True

    async def get_scenarios_for_user(self, user_id: int) -> list[Scenario]:
        """Get all scenarios available to a user (global + user's local)."""
        statement = (
            select(Scenario)
            .where(or_(col(Scenario.owner_id).is_(None), col(Scenario.owner_id) == user_id))
            .order_by(asc(col(Scenario.created_at)))
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def get_user_local_scenarios(self, user_id: int) -> list[Scenario]:
        """Get only a user's local scenarios."""
        statement = select(Scenario).where(col(Scenario.owner_id) == user_id).order_by(asc(col(Scenario.created_at)))
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def _copy_child_agents(self, original_id: int, new_scenario_id: int, user_id: int) -> int:
        """Clone agents belonging to ``original_id`` onto ``new_scenario_id``."""
        result = await self._session.execute(select(Agent).where(col(Agent.scenario_id) == original_id))
        originals = list(result.scalars().all())
        for agent in originals:
            self._session.add(
                Agent(
                    id=str(uuid.uuid4()),
                    name=agent.name,
                    scenario_id=new_scenario_id,
                    agent_personality_id=agent.agent_personality_id,
                    voice_id=agent.voice_id,
                    display_text_color=agent.display_text_color,
                    avatar_gcs_uri=agent.avatar_gcs_uri or "",
                    objective=agent.objective,
                    instructions=agent.instructions,
                    constraints=agent.constraints,
                    context=agent.context,
                    owner_id=user_id,
                )
            )
        return len(originals)

    async def _copy_child_feedback(self, original_id: int, new_scenario_id: int, user_id: int) -> int:
        """Clone feedback configurations belonging to ``original_id`` onto ``new_scenario_id``."""
        result = await self._session.execute(select(Feedback).where(col(Feedback.scenario_id) == original_id))
        originals = list(result.scalars().all())
        for feedback in originals:
            self._session.add(
                Feedback(
                    feedback_type=feedback.feedback_type,
                    scenario_id=new_scenario_id,
                    objective=feedback.objective,
                    instructions=feedback.instructions,
                    constraints=feedback.constraints,
                    context=feedback.context,
                    output_format=feedback.output_format,
                    owner_id=user_id,
                )
            )
        return len(originals)

    async def copy_scenario_to_user(
        self,
        scenario_id: int,
        user_id: int,
        copy_agents: bool = True,
        copy_feedback: bool = True,
    ) -> Scenario:
        """Atomically copy an accessible scenario (and optional children) to a user."""
        original = await self._session.get(Scenario, scenario_id)
        if not original:
            raise HTTPException(status_code=404, detail="Scenario not found")
        if original.owner_id is not None and original.owner_id != user_id:
            raise HTTPException(status_code=403, detail="Access denied to this scenario")

        new_scenario = Scenario(
            name=f"{original.name} (Copy)",
            description=original.description,
            overview=original.overview,
            system_instructions=original.system_instructions,
            initial_prompt=original.initial_prompt,
            teaching_objectives=original.teaching_objectives or "",
            owner_id=user_id,
        )
        self._session.add(new_scenario)
        await self._session.flush()
        assert new_scenario.id is not None  # noqa: S101

        agent_count = await self._copy_child_agents(scenario_id, new_scenario.id, user_id) if copy_agents else 0
        feedback_count = await self._copy_child_feedback(scenario_id, new_scenario.id, user_id) if copy_feedback else 0
        await self._session.flush()
        await self._session.refresh(new_scenario)
        logger.info(
            "scenario_copied_to_user",
            original_id=scenario_id,
            new_id=new_scenario.id,
            user_id=user_id,
            agent_count=agent_count,
            feedback_count=feedback_count,
        )
        return new_scenario
