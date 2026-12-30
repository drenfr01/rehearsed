"""Shared CRUD service, actor model, and DTO mappers for admin and user-content routers."""

from dataclasses import dataclass
from typing import Self

from fastapi import HTTPException

from app.models.agent import Agent, AgentPersonality, AgentVoice, VoicePitch, VoiceType
from app.models.feedback import Feedback
from app.models.scenario import Scenario
from app.models.user import User
from app.schemas.agent import (
    AgentCreate,
    AgentPersonalityCreate,
    AgentPersonalityResponse,
    AgentPersonalityUpdate,
    AgentResponse,
    AgentUpdate,
    AgentVoiceResponse,
)
from app.schemas.feedback import FeedbackCreate, FeedbackResponse, FeedbackUpdate
from app.schemas.scenario import (
    ScenarioAdminResponse,
    ScenarioCreateRequest,
    ScenarioUpdateRequest,
    ScenarioWithOwnerResponse,
)
from app.services.database.exceptions import DuplicateEntityError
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


@dataclass(frozen=True, slots=True)
class ContentActor:
    """Explicit caller identity used to enforce access control in ContentService."""

    user_id: int | None
    is_admin: bool

    @classmethod
    def admin(cls) -> Self:
        """Build an admin actor with global write access."""
        return cls(user_id=None, is_admin=True)

    @classmethod
    def for_user(cls, user: User) -> Self:
        """Build a non-admin actor scoped to the authenticated user."""
        if user.id is None:
            raise HTTPException(
                status_code=401,
                detail="Invalid authentication credentials",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return cls(user_id=user.id, is_admin=False)


def _require_id(value: int | None, entity: str) -> int:
    """Ensure a persisted ORM model has an integer primary key."""
    if value is None:
        raise RuntimeError(f"{entity} is missing primary key")
    return value


def _require_actor_user_id(actor: ContentActor) -> int:
    """Ensure an actor has a concrete user ID for ownership-scoped operations."""
    if actor.user_id is None:
        raise HTTPException(status_code=403, detail="User context is required for this operation")
    return actor.user_id


def to_scenario_response(scenario: Scenario) -> ScenarioAdminResponse:
    """Map a Scenario ORM model to ScenarioAdminResponse including ownership."""
    return ScenarioAdminResponse(
        id=_require_id(scenario.id, "Scenario"),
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


def to_scenario_with_owner_response(scenario: Scenario) -> ScenarioWithOwnerResponse:
    """Map a Scenario ORM model to ScenarioWithOwnerResponse including ownership."""
    return ScenarioWithOwnerResponse(
        id=_require_id(scenario.id, "Scenario"),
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


def to_agent_voice_response(voice: AgentVoice) -> AgentVoiceResponse:
    """Map an AgentVoice ORM model to AgentVoiceResponse."""
    return AgentVoiceResponse(
        id=_require_id(voice.id, "AgentVoice"),
        voice_name=voice.voice_name,
        display_name=voice.display_name,
        voice_type=VoiceType(voice.voice_type),
        prompt=voice.prompt,
        base_voice=voice.base_voice,
        gender=voice.gender,
        pitch=VoicePitch(voice.pitch) if voice.pitch else None,
        accent=voice.accent,
        live_fallback_voice_name=voice.live_fallback_voice_name,
        created_at=voice.created_at,
    )


def to_personality_response(personality: AgentPersonality) -> AgentPersonalityResponse:
    """Map an AgentPersonality ORM model to AgentPersonalityResponse including ownership."""
    return AgentPersonalityResponse(
        id=_require_id(personality.id, "AgentPersonality"),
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
    return FeedbackResponse(
        id=_require_id(feedback.id, "Feedback"),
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
    """Unified CRUD, access control, and copy operations shared by admin and user-content APIs."""

    def __init__(self, uow: UnitOfWork) -> None:
        """Initialize the service with a request-scoped UnitOfWork."""
        self._uow = uow

    def _assert_can_read(self, resource_owner_id: int | None, actor: ContentActor, entity: str) -> None:
        """Raise 403 when a non-admin actor targets another user's private resource."""
        if not actor.is_admin and resource_owner_id is not None and resource_owner_id != actor.user_id:
            raise HTTPException(status_code=403, detail=f"You don't have access to this {entity.lower()}")

    def _assert_can_mutate(self, resource_owner_id: int | None, actor: ContentActor, entity: str, action: str) -> None:
        """Raise 403 when a non-admin actor attempts to modify or delete an unowned resource."""
        if not actor.is_admin and resource_owner_id != actor.user_id:
            raise HTTPException(
                status_code=403,
                detail=f"You don't have permission to {action} this {entity.lower()}",
            )

    def _owner_for_create(self, actor: ContentActor) -> int | None:
        """Return ``None`` for admin-created global content or the caller's user ID."""
        return None if actor.is_admin else _require_actor_user_id(actor)

    async def _require_scenario(self, scenario_id: int, actor: ContentActor, label: str = "Scenario") -> Scenario:
        """Verify a scenario exists and is readable by ``actor``."""
        scenario = await self._uow.scenarios.get_scenario(scenario_id)
        if not scenario:
            raise HTTPException(status_code=404, detail=f"{label} not found")
        self._assert_can_read(scenario.owner_id, actor, label)
        return scenario

    async def _require_personality(self, personality_id: int, actor: ContentActor) -> AgentPersonality:
        """Verify a personality exists and is readable by ``actor``."""
        personality = await self._uow.agents.get_agent_personality(personality_id)
        if not personality:
            raise HTTPException(status_code=404, detail="Agent personality not found")
        self._assert_can_read(personality.owner_id, actor, "personality")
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

    async def list_scenarios(self, *, actor: ContentActor) -> list[ScenarioAdminResponse]:
        """List all scenarios (admin) or the actor's local scenarios."""
        rows = (
            await self._uow.scenarios.get_all_scenarios()
            if actor.is_admin
            else await self._uow.scenarios.get_user_local_scenarios(_require_actor_user_id(actor))
        )
        return [to_scenario_response(s) for s in rows]

    async def get_scenario(self, scenario_id: int) -> ScenarioAdminResponse:
        """Get a single scenario by ID or raise 404."""
        scenario = await self._uow.scenarios.get_scenario(scenario_id)
        if not scenario:
            raise HTTPException(status_code=404, detail="Scenario not found")
        return to_scenario_response(scenario)

    async def create_scenario(self, data: ScenarioCreateRequest, *, actor: ContentActor) -> ScenarioAdminResponse:
        """Create a global (admin) or user-local scenario."""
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
                initial_whiteboard_state=(
                    data.initial_whiteboard_state.model_dump() if data.initial_whiteboard_state is not None else None
                ),
                representation_rules=data.representation_rules,
                owner_id=self._owner_for_create(actor),
            )
        )
        return to_scenario_response(scenario)

    async def update_scenario(
        self,
        scenario_id: int,
        data: ScenarioUpdateRequest,
        *,
        actor: ContentActor,
    ) -> ScenarioAdminResponse:
        """Update a scenario after verifying existence and ownership."""
        existing = await self._uow.scenarios.get_scenario(scenario_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Scenario not found")
        self._assert_can_mutate(existing.owner_id, actor, "scenario", "edit")

        scenario = await self._uow.scenarios.update_scenario(
            scenario_id,
            ScenarioUpdateData(
                name=sanitize_string(data.name) if data.name is not None else None,
                description=data.description,
                overview=data.overview,
                system_instructions=data.system_instructions,
                initial_prompt=data.initial_prompt,
                teaching_objectives=data.teaching_objectives,
                whiteboard_enabled=data.whiteboard_enabled,
                in_the_moment_feedback_enabled=data.in_the_moment_feedback_enabled,
                initial_whiteboard_state=(
                    data.initial_whiteboard_state.model_dump() if data.initial_whiteboard_state is not None else None
                ),
                representation_rules=data.representation_rules,
            ),
        )
        return to_scenario_response(scenario)

    async def delete_scenario(self, scenario_id: int, *, actor: ContentActor) -> None:
        """Delete a scenario after verifying existence and ownership."""
        existing = await self._uow.scenarios.get_scenario(scenario_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Scenario not found")
        self._assert_can_mutate(existing.owner_id, actor, "scenario", "delete")
        await self._uow.scenarios.delete_scenario(scenario_id)

    async def copy_scenario(self, scenario_id: int, *, actor: ContentActor) -> ScenarioAdminResponse:
        """Copy an accessible scenario and its agents/feedback to the actor."""
        user_id = _require_actor_user_id(actor)
        await self._require_scenario(scenario_id, actor)
        copied = await self._uow.scenarios.copy_scenario_to_user(scenario_id, user_id, copy_agents=True)
        return to_scenario_response(copied)

    # ========== Agent Personalities ==========

    async def list_personalities(self, *, actor: ContentActor) -> list[AgentPersonalityResponse]:
        """List all personalities (admin) or the actor's local personalities."""
        rows = (
            await self._uow.agents.get_all_agent_personalities()
            if actor.is_admin
            else await self._uow.agents.get_user_local_agent_personalities(_require_actor_user_id(actor))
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
        actor: ContentActor,
    ) -> AgentPersonalityResponse:
        """Create a global (admin) or user-local agent personality."""
        personality = await self._uow.agents.create_agent_personality(
            name=sanitize_string(data.name),
            personality_description=data.personality_description,
            owner_id=self._owner_for_create(actor),
        )
        return to_personality_response(personality)

    async def update_personality(
        self,
        personality_id: int,
        data: AgentPersonalityUpdate,
        *,
        actor: ContentActor,
    ) -> AgentPersonalityResponse:
        """Update a personality after verifying existence and ownership."""
        existing = await self._uow.agents.get_agent_personality(personality_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Agent personality not found")
        self._assert_can_mutate(existing.owner_id, actor, "personality", "edit")

        personality = await self._uow.agents.update_agent_personality(
            personality_id,
            name=sanitize_string(data.name) if data.name is not None else None,
            personality_description=data.personality_description,
        )
        return to_personality_response(personality)

    async def delete_personality(self, personality_id: int, *, actor: ContentActor) -> None:
        """Delete a personality after verifying existence and ownership."""
        existing = await self._uow.agents.get_agent_personality(personality_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Agent personality not found")
        self._assert_can_mutate(existing.owner_id, actor, "personality", "delete")
        await self._uow.agents.delete_agent_personality(personality_id)

    async def copy_personality(self, personality_id: int, *, actor: ContentActor) -> AgentPersonalityResponse:
        """Copy an accessible personality to the actor."""
        user_id = _require_actor_user_id(actor)
        await self._require_personality(personality_id, actor)
        copied = await self._uow.agents.copy_agent_personality_to_user(personality_id, user_id)
        return to_personality_response(copied)

    # ========== Agents ==========

    async def list_agents(self, *, actor: ContentActor) -> list[AgentResponse]:
        """List all agents (admin) or the actor's local agents."""
        rows = (
            await self._uow.agents.get_all_agents()
            if actor.is_admin
            else await self._uow.agents.get_user_local_agents(_require_actor_user_id(actor))
        )
        return [to_agent_response(a) for a in rows]

    async def get_agent(self, agent_id: str) -> AgentResponse:
        """Get a single agent by ID or raise 404."""
        agent = await self._uow.agents.get_agent(agent_id)
        if not agent:
            raise HTTPException(status_code=404, detail="Agent not found")
        return to_agent_response(agent)

    async def create_agent(self, data: AgentCreate, *, actor: ContentActor) -> AgentResponse:
        """Create a global (admin) or user-local agent after validating references."""
        await self._require_scenario(data.scenario_id, actor)
        await self._require_personality(data.agent_personality_id, actor)
        voice_id, _ = await self._resolve_voice(data.voice)
        color = sanitize_string(data.display_text_color) if data.display_text_color is not None else ""
        try:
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
                    owner_id=self._owner_for_create(actor),
                )
            )
        except DuplicateEntityError as err:
            raise HTTPException(status_code=409, detail=str(err)) from err
        return to_agent_response(agent)

    async def update_agent(self, agent_id: str, data: AgentUpdate, *, actor: ContentActor) -> AgentResponse:
        """Update an agent after validating ownership and optional foreign keys."""
        existing = await self._uow.agents.get_agent(agent_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Agent not found")
        self._assert_can_mutate(existing.owner_id, actor, "agent", "edit")

        if data.scenario_id is not None:
            await self._require_scenario(data.scenario_id, actor)
        if data.agent_personality_id is not None:
            await self._require_personality(data.agent_personality_id, actor)
        voice_id, clear_voice = await self._resolve_voice(data.voice)
        color = sanitize_string(data.display_text_color) if data.display_text_color is not None else None
        agent = await self._uow.agents.update_agent(
            agent_id,
            AgentUpdateData(
                name=sanitize_string(data.name) if data.name is not None else None,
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
        )
        return to_agent_response(agent)

    async def delete_agent(self, agent_id: str, *, actor: ContentActor) -> None:
        """Delete an agent after verifying existence and ownership."""
        existing = await self._uow.agents.get_agent(agent_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Agent not found")
        self._assert_can_mutate(existing.owner_id, actor, "agent", "delete")
        await self._uow.agents.delete_agent(agent_id)

    async def copy_agent(self, agent_id: str, target_scenario_id: int, *, actor: ContentActor) -> AgentResponse:
        """Copy an accessible agent onto a target scenario owned by the actor."""
        user_id = _require_actor_user_id(actor)
        original = await self._uow.agents.get_agent(agent_id)
        if not original:
            raise HTTPException(status_code=404, detail="Agent not found")
        self._assert_can_read(original.owner_id, actor, "agent")

        target_scenario = await self._uow.scenarios.get_scenario(target_scenario_id)
        if not target_scenario:
            raise HTTPException(status_code=404, detail="Target scenario not found")
        if not actor.is_admin and target_scenario.owner_id != user_id:
            raise HTTPException(status_code=403, detail="Target scenario must be owned by you")

        copied = await self._uow.agents.copy_agent_to_user(agent_id, user_id, target_scenario_id)
        return to_agent_response(copied)

    # ========== Feedback ==========

    async def list_feedback(self, *, actor: ContentActor) -> list[FeedbackResponse]:
        """List all feedback (admin) or the actor's local feedback."""
        rows = (
            await self._uow.feedback.get_all_feedback()
            if actor.is_admin
            else await self._uow.feedback.get_user_local_feedback(_require_actor_user_id(actor))
        )
        return [to_feedback_response(f) for f in rows]

    async def get_feedback(self, feedback_id: int) -> FeedbackResponse:
        """Get a single feedback config by ID or raise 404."""
        feedback = await self._uow.feedback.get_feedback(feedback_id)
        if not feedback:
            raise HTTPException(status_code=404, detail="Feedback not found")
        return to_feedback_response(feedback)

    async def create_feedback(self, data: FeedbackCreate, *, actor: ContentActor) -> FeedbackResponse:
        """Create a global (admin) or user-local feedback configuration."""
        await self._require_scenario(data.scenario_id, actor)
        feedback = await self._uow.feedback.create_feedback(
            FeedbackCreateData(
                feedback_type=data.feedback_type,
                scenario_id=data.scenario_id,
                objective=data.objective,
                instructions=data.instructions,
                constraints=data.constraints,
                context=data.context,
                output_format=data.output_format or "",
                owner_id=self._owner_for_create(actor),
            )
        )
        return to_feedback_response(feedback)

    async def update_feedback(
        self,
        feedback_id: int,
        data: FeedbackUpdate,
        *,
        actor: ContentActor,
    ) -> FeedbackResponse:
        """Update feedback configuration after verifying ownership and target scenario."""
        existing = await self._uow.feedback.get_feedback(feedback_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Feedback not found")
        self._assert_can_mutate(existing.owner_id, actor, "feedback", "edit")
        if data.scenario_id is not None:
            await self._require_scenario(data.scenario_id, actor)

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
        )
        return to_feedback_response(feedback)

    async def delete_feedback(self, feedback_id: int, *, actor: ContentActor) -> None:
        """Delete feedback configuration after verifying existence and ownership."""
        existing = await self._uow.feedback.get_feedback(feedback_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Feedback not found")
        self._assert_can_mutate(existing.owner_id, actor, "feedback", "delete")
        await self._uow.feedback.delete_feedback(feedback_id)

    async def copy_feedback(self, feedback_id: int, *, actor: ContentActor) -> FeedbackResponse:
        """Copy an accessible feedback configuration to the actor."""
        user_id = _require_actor_user_id(actor)
        original = await self._uow.feedback.get_feedback(feedback_id)
        if not original:
            raise HTTPException(status_code=404, detail="Feedback not found")
        self._assert_can_read(original.owner_id, actor, "feedback")
        copied = await self._uow.feedback.copy_feedback_to_user(feedback_id, user_id)
        return to_feedback_response(copied)
