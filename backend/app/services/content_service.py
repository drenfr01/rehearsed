"""Shared CRUD service and DTO mappers for admin and user-content routers."""

from fastapi import HTTPException

from app.models.agent import Agent, AgentPersonality
from app.models.feedback import Feedback
from app.models.scenario import Scenario
from app.schemas.agent import (
    AgentCreate,
    AgentPersonalityCreate,
    AgentPersonalityResponse,
    AgentPersonalityUpdate,
    AgentResponse,
    AgentUpdate,
)
from app.schemas.feedback import FeedbackCreate, FeedbackResponse, FeedbackUpdate
from app.schemas.scenario import (
    ScenarioAdminResponse,
    ScenarioCreateRequest,
    ScenarioUpdateRequest,
)
from app.services.database.params import (
    AgentCreateData,
    AgentUpdateData,
    FeedbackCreateData,
    FeedbackUpdateData,
    ScenarioCreateData,
    ScenarioUpdateData,
)
from app.services.database.uow import UnitOfWork
from app.utils.sanitization import sanitize_string


def to_scenario_response(scenario: Scenario) -> ScenarioAdminResponse:
    """Map a Scenario ORM model to ScenarioAdminResponse including ownership."""
    assert scenario.id is not None  # noqa: S101
    return ScenarioAdminResponse(
        id=scenario.id,
        name=scenario.name,
        description=scenario.description,
        overview=scenario.overview,
        system_instructions=scenario.system_instructions,
        initial_prompt=scenario.initial_prompt,
        teaching_objectives=scenario.teaching_objectives or "",
        whiteboard_enabled=scenario.whiteboard_enabled,
        in_the_moment_feedback_enabled=scenario.in_the_moment_feedback_enabled,
        initial_whiteboard_state=scenario.initial_whiteboard_state,
        representation_rules=scenario.representation_rules,
        created_at=scenario.created_at,
        owner_id=scenario.owner_id,
        is_global=scenario.owner_id is None,
    )


def to_personality_response(personality: AgentPersonality) -> AgentPersonalityResponse:
    """Map an AgentPersonality ORM model to AgentPersonalityResponse including ownership."""
    assert personality.id is not None  # noqa: S101
    return AgentPersonalityResponse(
        id=personality.id,
        name=personality.name,
        personality_description=personality.personality_description,
        created_at=personality.created_at,
        owner_id=personality.owner_id,
        is_global=personality.owner_id is None,
    )


def to_agent_response(agent: Agent, *, include_personality: bool = False) -> AgentResponse:
    """Map an Agent ORM model to AgentResponse including voice name and ownership."""
    personality_dto = (
        to_personality_response(agent.agent_personality)
        if include_personality and agent.agent_personality is not None
        else None
    )
    return AgentResponse(
        id=agent.id,
        name=agent.name,
        scenario_id=agent.scenario_id,
        agent_personality_id=agent.agent_personality_id,
        agent_personality=personality_dto,
        voice=agent.voice.voice_name if agent.voice else "",
        display_text_color=agent.display_text_color,
        avatar_gcs_uri=agent.avatar_gcs_uri or "",
        objective=agent.objective,
        instructions=agent.instructions,
        constraints=agent.constraints,
        context=agent.context,
        created_at=agent.created_at,
        owner_id=agent.owner_id,
        is_global=agent.owner_id is None,
    )


def to_feedback_response(feedback: Feedback) -> FeedbackResponse:
    """Map a Feedback ORM model to FeedbackResponse including ownership."""
    assert feedback.id is not None  # noqa: S101
    return FeedbackResponse(
        id=feedback.id,
        feedback_type=feedback.feedback_type,
        scenario_id=feedback.scenario_id,
        objective=feedback.objective,
        instructions=feedback.instructions,
        constraints=feedback.constraints,
        context=feedback.context,
        output_format=feedback.output_format,
        created_at=feedback.created_at,
        owner_id=feedback.owner_id,
        is_global=feedback.owner_id is None,
    )


class ContentService:
    """Unified CRUD and copy operations shared between admin and user-content APIs."""

    def __init__(self, uow: UnitOfWork) -> None:
        """Initialize the service with a request-scoped UnitOfWork."""
        self._uow = uow

    async def _require_scenario(self, scenario_id: int, owner_id: int | None, label: str = "Scenario") -> Scenario:
        """Verify a scenario exists and is accessible to ``owner_id`` when scoped."""
        scenario = await self._uow.scenarios.get_scenario(scenario_id)
        if not scenario:
            raise HTTPException(status_code=404, detail=f"{label} not found")
        if owner_id is not None and scenario.owner_id is not None and scenario.owner_id != owner_id:
            raise HTTPException(status_code=403, detail=f"You don't have access to this {label.lower()}")
        return scenario

    async def _require_personality(self, personality_id: int, owner_id: int | None) -> AgentPersonality:
        """Verify a personality exists and is accessible to ``owner_id`` when scoped."""
        personality = await self._uow.agents.get_agent_personality(personality_id)
        if not personality:
            raise HTTPException(status_code=404, detail="Agent personality not found")
        if owner_id is not None and personality.owner_id is not None and personality.owner_id != owner_id:
            raise HTTPException(status_code=403, detail="You don't have access to this personality")
        return personality

    async def _resolve_voice(self, raw_voice: str | None) -> tuple[int | None, bool]:
        """Resolve a voice name to ``(voice_id, clear_voice)``, raising 404 if unknown."""
        if raw_voice == "":
            return None, True
        if not raw_voice:
            return None, False
        voice_name = sanitize_string(raw_voice)
        voice = await self._uow.agents.get_agent_voice_by_name(voice_name)
        if not voice:
            raise HTTPException(status_code=404, detail=f"Voice '{voice_name}' not found")
        return voice.id, False

    # ========== Scenarios ==========

    async def list_scenarios(self, *, owner_id: int | None = None) -> list[ScenarioAdminResponse]:
        """List all scenarios (admin) or a user's local scenarios."""
        rows = (
            await self._uow.scenarios.get_all_scenarios()
            if owner_id is None
            else await self._uow.scenarios.get_user_local_scenarios(owner_id)
        )
        return [to_scenario_response(s) for s in rows]

    async def get_scenario(self, scenario_id: int) -> ScenarioAdminResponse:
        """Get a single scenario by ID or raise 404."""
        scenario = await self._uow.scenarios.get_scenario(scenario_id)
        if not scenario:
            raise HTTPException(status_code=404, detail="Scenario not found")
        return to_scenario_response(scenario)

    async def create_scenario(
        self,
        data: ScenarioCreateRequest,
        *,
        owner_id: int | None = None,
    ) -> ScenarioAdminResponse:
        """Create a global or user-local scenario."""
        scenario = await self._uow.scenarios.create_scenario(
            ScenarioCreateData(
                name=sanitize_string(data.name),
                description=data.description,
                overview=data.overview,
                system_instructions=data.system_instructions,
                initial_prompt=data.initial_prompt,
                teaching_objectives=data.teaching_objectives,
                whiteboard_enabled=data.whiteboard_enabled,
                in_the_moment_feedback_enabled=data.in_the_moment_feedback_enabled,
                initial_whiteboard_state=data.initial_whiteboard_state,
                representation_rules=data.representation_rules,
                owner_id=owner_id,
            )
        )
        return to_scenario_response(scenario)

    async def update_scenario(
        self,
        scenario_id: int,
        data: ScenarioUpdateRequest,
        *,
        owner_id: int | None = None,
    ) -> ScenarioAdminResponse:
        """Update a scenario with optional ownership enforcement."""
        scenario = await self._uow.scenarios.update_scenario(
            scenario_id,
            ScenarioUpdateData(
                name=sanitize_string(data.name) if data.name else None,
                description=data.description,
                overview=data.overview,
                system_instructions=data.system_instructions,
                initial_prompt=data.initial_prompt,
                teaching_objectives=data.teaching_objectives,
                whiteboard_enabled=data.whiteboard_enabled,
                in_the_moment_feedback_enabled=data.in_the_moment_feedback_enabled,
                initial_whiteboard_state=data.initial_whiteboard_state,
                representation_rules=data.representation_rules,
            ),
            owner_id=owner_id,
        )
        return to_scenario_response(scenario)

    async def delete_scenario(self, scenario_id: int, *, owner_id: int | None = None) -> None:
        """Delete a scenario or raise 404/403."""
        deleted = await self._uow.scenarios.delete_scenario(scenario_id, owner_id=owner_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Scenario not found")

    async def copy_scenario(self, scenario_id: int, user_id: int) -> ScenarioAdminResponse:
        """Copy an accessible scenario and its agents/feedback to a user."""
        copied = await self._uow.scenarios.copy_scenario_to_user(scenario_id, user_id, copy_agents=True)
        return to_scenario_response(copied)

    # ========== Agent Personalities ==========

    async def list_personalities(self, *, owner_id: int | None = None) -> list[AgentPersonalityResponse]:
        """List all personalities (admin) or a user's local personalities."""
        rows = (
            await self._uow.agents.get_all_agent_personalities()
            if owner_id is None
            else await self._uow.agents.get_user_local_agent_personalities(owner_id)
        )
        return [to_personality_response(p) for p in rows]

    async def get_personality(self, personality_id: int) -> AgentPersonalityResponse:
        """Get a single personality by ID or raise 404."""
        personality = await self._uow.agents.get_agent_personality(personality_id)
        if not personality:
            raise HTTPException(status_code=404, detail="Agent personality not found")
        return to_personality_response(personality)

    async def create_personality(
        self,
        data: AgentPersonalityCreate,
        *,
        owner_id: int | None = None,
    ) -> AgentPersonalityResponse:
        """Create a global or user-local agent personality."""
        personality = await self._uow.agents.create_agent_personality(
            name=sanitize_string(data.name),
            personality_description=data.personality_description,
            owner_id=owner_id,
        )
        return to_personality_response(personality)

    async def update_personality(
        self,
        personality_id: int,
        data: AgentPersonalityUpdate,
        *,
        owner_id: int | None = None,
    ) -> AgentPersonalityResponse:
        """Update a personality with optional ownership enforcement."""
        personality = await self._uow.agents.update_agent_personality(
            personality_id,
            name=sanitize_string(data.name) if data.name else None,
            personality_description=data.personality_description,
            owner_id=owner_id,
        )
        return to_personality_response(personality)

    async def delete_personality(self, personality_id: int, *, owner_id: int | None = None) -> None:
        """Delete a personality or raise 404/403."""
        deleted = await self._uow.agents.delete_agent_personality(personality_id, owner_id=owner_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Agent personality not found")

    async def copy_personality(self, personality_id: int, user_id: int) -> AgentPersonalityResponse:
        """Copy an accessible personality to a user."""
        copied = await self._uow.agents.copy_agent_personality_to_user(personality_id, user_id)
        return to_personality_response(copied)

    # ========== Agents ==========

    async def list_agents(self, *, owner_id: int | None = None) -> list[AgentResponse]:
        """List all agents (admin) or a user's local agents."""
        rows = (
            await self._uow.agents.get_all_agents()
            if owner_id is None
            else await self._uow.agents.get_user_local_agents(owner_id)
        )
        return [to_agent_response(a) for a in rows]

    async def get_agent(self, agent_id: str) -> AgentResponse:
        """Get a single agent by ID or raise 404."""
        agent = await self._uow.agents.get_agent(agent_id)
        if not agent:
            raise HTTPException(status_code=404, detail="Agent not found")
        return to_agent_response(agent)

    async def create_agent(self, data: AgentCreate, *, owner_id: int | None = None) -> AgentResponse:
        """Create a global or user-local agent after validating references."""
        await self._require_scenario(data.scenario_id, owner_id)
        await self._require_personality(data.agent_personality_id, owner_id)
        voice_id, _ = await self._resolve_voice(data.voice)
        color = sanitize_string(data.display_text_color) if data.display_text_color else ""
        agent = await self._uow.agents.create_agent(
            AgentCreateData(
                agent_id=sanitize_string(data.id),
                name=sanitize_string(data.name),
                scenario_id=data.scenario_id,
                agent_personality_id=data.agent_personality_id,
                voice_id=voice_id,
                display_text_color=color,
                avatar_gcs_uri=data.avatar_gcs_uri or "",
                objective=data.objective or "",
                instructions=data.instructions or "",
                constraints=data.constraints or "",
                context=data.context or "",
                owner_id=owner_id,
            )
        )
        return to_agent_response(agent)

    async def update_agent(
        self,
        agent_id: str,
        data: AgentUpdate,
        *,
        owner_id: int | None = None,
    ) -> AgentResponse:
        """Update an agent after validating optional foreign keys and ownership."""
        if data.scenario_id is not None:
            await self._require_scenario(data.scenario_id, owner_id)
        if data.agent_personality_id is not None:
            await self._require_personality(data.agent_personality_id, owner_id)
        voice_id, clear_voice = await self._resolve_voice(data.voice)
        color = sanitize_string(data.display_text_color) if data.display_text_color else None
        agent = await self._uow.agents.update_agent(
            agent_id,
            AgentUpdateData(
                name=sanitize_string(data.name) if data.name else None,
                voice_id=voice_id,
                display_text_color=color,
                avatar_gcs_uri=data.avatar_gcs_uri,
                objective=data.objective,
                instructions=data.instructions,
                constraints=data.constraints,
                context=data.context,
                scenario_id=data.scenario_id,
                agent_personality_id=data.agent_personality_id,
                clear_voice=clear_voice,
            ),
            owner_id=owner_id,
        )
        return to_agent_response(agent)

    async def delete_agent(self, agent_id: str, *, owner_id: int | None = None) -> None:
        """Delete an agent or raise 404/403."""
        deleted = await self._uow.agents.delete_agent(agent_id, owner_id=owner_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Agent not found")

    async def copy_agent(self, agent_id: str, user_id: int, target_scenario_id: int) -> AgentResponse:
        """Copy an accessible agent onto an accessible target scenario."""
        await self._require_scenario(target_scenario_id, user_id, label="Target scenario")
        copied = await self._uow.agents.copy_agent_to_user(agent_id, user_id, target_scenario_id)
        return to_agent_response(copied)

    # ========== Feedback ==========

    async def list_feedback(self, *, owner_id: int | None = None) -> list[FeedbackResponse]:
        """List all feedback (admin) or a user's local feedback."""
        rows = (
            await self._uow.feedback.get_all_feedback()
            if owner_id is None
            else await self._uow.feedback.get_user_local_feedback(owner_id)
        )
        return [to_feedback_response(f) for f in rows]

    async def get_feedback(self, feedback_id: int) -> FeedbackResponse:
        """Get a single feedback config by ID or raise 404."""
        feedback = await self._uow.feedback.get_feedback(feedback_id)
        if not feedback:
            raise HTTPException(status_code=404, detail="Feedback not found")
        return to_feedback_response(feedback)

    async def create_feedback(self, data: FeedbackCreate, *, owner_id: int | None = None) -> FeedbackResponse:
        """Create a global or user-local feedback configuration."""
        feedback = await self._uow.feedback.create_feedback(
            FeedbackCreateData(
                feedback_type=data.feedback_type,
                scenario_id=data.scenario_id,
                objective=data.objective,
                instructions=data.instructions,
                constraints=data.constraints,
                context=data.context,
                output_format=data.output_format or "",
                owner_id=owner_id,
            )
        )
        return to_feedback_response(feedback)

    async def update_feedback(
        self,
        feedback_id: int,
        data: FeedbackUpdate,
        *,
        owner_id: int | None = None,
    ) -> FeedbackResponse:
        """Update feedback configuration with optional ownership enforcement."""
        feedback = await self._uow.feedback.update_feedback(
            feedback_id,
            FeedbackUpdateData(
                feedback_type=data.feedback_type,
                scenario_id=data.scenario_id,
                objective=data.objective,
                instructions=data.instructions,
                constraints=data.constraints,
                context=data.context,
                output_format=data.output_format,
            ),
            owner_id=owner_id,
        )
        return to_feedback_response(feedback)

    async def delete_feedback(self, feedback_id: int, *, owner_id: int | None = None) -> None:
        """Delete feedback configuration or raise 404/403."""
        deleted = await self._uow.feedback.delete_feedback(feedback_id, owner_id=owner_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Feedback not found")

    async def copy_feedback(self, feedback_id: int, user_id: int) -> FeedbackResponse:
        """Copy an accessible feedback configuration to a user."""
        copied = await self._uow.feedback.copy_feedback_to_user(feedback_id, user_id)
        return to_feedback_response(copied)
