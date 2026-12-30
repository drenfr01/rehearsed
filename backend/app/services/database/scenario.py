"""Scenario database repository (async)."""

import uuid

from sqlalchemy import asc, delete, or_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.agent import Agent
from app.models.feedback import Feedback
from app.models.scenario import Scenario
from app.models.simulation import SimulationSession
from app.services.database.exceptions import EntityNotFoundError
from app.services.database.params import ScenarioCreateData, ScenarioUpdateData


class ScenarioRepository:
    """Async repository for Scenario model database operations."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session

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
            whiteboard_enabled=data.whiteboard_enabled,
            in_the_moment_feedback_enabled=data.in_the_moment_feedback_enabled,
            initial_whiteboard_state=data.initial_whiteboard_state,
            representation_rules=data.representation_rules,
        )
        self._session.add(scenario)
        await self._session.flush()
        await self._session.refresh(scenario)
        logger.info("scenario_created", scenario_id=scenario.id, name=data.name, owner_id=data.owner_id)
        return scenario

    async def get_scenario(self, scenario_id: int) -> Scenario | None:
        """Get a scenario by ID."""
        return await self._session.get(Scenario, scenario_id)

    async def update_scenario(self, scenario_id: int, data: ScenarioUpdateData) -> Scenario:
        """Update an existing scenario."""
        scenario = await self._session.get(Scenario, scenario_id)
        if not scenario:
            raise EntityNotFoundError("Scenario not found")

        for field_name in (
            "name",
            "description",
            "overview",
            "system_instructions",
            "initial_prompt",
            "teaching_objectives",
            "whiteboard_enabled",
            "in_the_moment_feedback_enabled",
            "initial_whiteboard_state",
            "representation_rules",
        ):
            value = getattr(data, field_name)
            if value is not None:
                setattr(scenario, field_name, value)

        await self._session.flush()
        logger.info("scenario_updated", scenario_id=scenario_id)
        return scenario

    async def delete_scenario(self, scenario_id: int) -> bool:
        """Delete a scenario and its child agents/feedback atomically, returning False if missing."""
        scenario = await self._session.get(Scenario, scenario_id)
        if not scenario:
            return False

        await self._session.execute(
            update(SimulationSession).where(col(SimulationSession.scenario_id) == scenario_id).values(scenario_id=None)
        )
        await self._session.execute(delete(Agent).where(col(Agent.scenario_id) == scenario_id))
        await self._session.execute(delete(Feedback).where(col(Feedback.scenario_id) == scenario_id))
        await self._session.execute(delete(Scenario).where(col(Scenario.id) == scenario_id))
        await self._session.flush()
        logger.info("scenario_deleted", scenario_id=scenario_id)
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
        """Atomically copy a scenario (and optional children) to a user."""
        original = await self._session.get(Scenario, scenario_id)
        if not original:
            raise EntityNotFoundError("Scenario not found")

        new_scenario = Scenario(
            name=f"{original.name} (Copy)",
            description=original.description,
            overview=original.overview,
            system_instructions=original.system_instructions,
            initial_prompt=original.initial_prompt,
            teaching_objectives=original.teaching_objectives or "",
            whiteboard_enabled=original.whiteboard_enabled,
            in_the_moment_feedback_enabled=original.in_the_moment_feedback_enabled,
            initial_whiteboard_state=original.initial_whiteboard_state,
            representation_rules=original.representation_rules,
            owner_id=user_id,
        )
        self._session.add(new_scenario)
        await self._session.flush()
        if new_scenario.id is None:
            raise RuntimeError("Flushed scenario missing primary key")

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
