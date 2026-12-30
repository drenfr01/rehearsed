"""Application service for simulation practice run lifecycle and snapshotting."""

import uuid
from typing import Any

from fastapi import HTTPException

from app.core.config import compute_research_subject_id, settings
from app.models.agent import Agent
from app.models.feedback import FeedbackType
from app.models.scenario import Scenario
from app.models.simulation import OrchestratorBackend, SimulationSession
from app.models.user import User
from app.schemas.simulation import (
    AgentSnapshotData,
    DeleteSimulationSessionResponse,
    FeedbackSnapshotData,
    ScenarioSnapshotData,
    SimulationScenarioSnapshot,
    SimulationSessionCreateRequest,
    SimulationSessionResponse,
    SimulationSessionSummaryResponse,
)
from app.services.database.uow import UnitOfWork


def _require_id(value: int | None, entity: str) -> int:
    """Return an integer primary key or raise RuntimeError when unexpectedly missing."""
    if value is None:
        raise RuntimeError(f"{entity} is missing primary key")
    return value


def _to_summary_response(run: SimulationSession) -> SimulationSessionSummaryResponse:
    """Map a SimulationSession ORM instance to its lightweight summary DTO."""
    return SimulationSessionSummaryResponse(
        id=run.id,
        user_id=run.user_id,
        scenario_id=run.scenario_id,
        mode=run.mode,
        orchestrator_backend=run.orchestrator_backend,
        research_subject_id=run.research_subject_id,
        app_version=run.app_version,
        prompt_template_version=run.prompt_template_version,
        created_at=run.created_at,
    )


def _to_response(run: SimulationSession) -> SimulationSessionResponse:
    """Map a SimulationSession ORM instance to its full detail DTO."""
    return SimulationSessionResponse(
        id=run.id,
        user_id=run.user_id,
        scenario_id=run.scenario_id,
        mode=run.mode,
        orchestrator_backend=run.orchestrator_backend,
        research_subject_id=run.research_subject_id,
        app_version=run.app_version,
        prompt_template_version=run.prompt_template_version,
        scenario_snapshot=run.scenario_snapshot,
        resolved_llm_config=run.resolved_llm_config,
        created_at=run.created_at,
    )


def _snapshot_agent(agent: Agent) -> AgentSnapshotData:
    """Build a frozen snapshot DTO for a single student agent."""
    return AgentSnapshotData(
        id=agent.id,
        name=agent.name,
        personality=agent.agent_personality.personality_description if agent.agent_personality else "",
        voice=agent.voice.voice_name if agent.voice else "",
        display_text_color=agent.display_text_color,
        objective=agent.objective,
        instructions=agent.instructions,
        constraints=agent.constraints,
        context=agent.context,
    )


async def build_scenario_snapshot(uow: UnitOfWork, scenario: Scenario) -> dict[str, Any]:
    """Capture an immutable typed snapshot of a scenario, its agents, and its feedback."""
    scenario_id = _require_id(scenario.id, "Scenario")
    agents = await uow.agents.get_agents_by_scenario(scenario_id)
    inline_fb = await uow.feedback.get_feedback_by_type(FeedbackType.INLINE, scenario_id)
    summary_fb = await uow.feedback.get_feedback_by_type(FeedbackType.SUMMARY, scenario_id)

    snapshot = SimulationScenarioSnapshot(
        scenario=ScenarioSnapshotData(
            id=scenario_id,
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
        ),
        agents=[_snapshot_agent(agent) for agent in agents],
        feedback=FeedbackSnapshotData(
            inline=inline_fb.model_dump(mode="json") if inline_fb is not None else None,
            summary=summary_fb.model_dump(mode="json") if summary_fb is not None else None,
        ),
    )
    return snapshot.model_dump(mode="json")


class SimulationSessionService:
    """Orchestrates practice run creation, snapshotting, access checks, and deletion."""

    def __init__(self, uow: UnitOfWork) -> None:
        """Initialize service with a request-scoped UnitOfWork."""
        self._uow = uow

    async def _require_accessible_scenario(self, scenario_id: int, user_id: int) -> Scenario:
        """Load a scenario and raise 404/403 when missing or private to another user."""
        scenario = await self._uow.scenarios.get_scenario(scenario_id)
        if scenario is None:
            raise HTTPException(status_code=404, detail="Scenario not found")
        if scenario.owner_id is not None and scenario.owner_id != user_id:
            raise HTTPException(status_code=403, detail="Access denied to this scenario")
        return scenario

    async def _get_owned_run(self, run_id: str, user_id: int) -> SimulationSession:
        """Load a run and enforce ownership (404 if missing, 403 if owned by another user)."""
        run = await self._uow.simulation_sessions.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Simulation session not found")
        if run.user_id != user_id:
            raise HTTPException(status_code=403, detail="Access denied to this simulation session")
        return run

    async def _build_scenario_snapshot(self, scenario: Scenario) -> dict[str, Any]:
        """Capture an immutable typed snapshot of a scenario, its agents, and its feedback."""
        return await build_scenario_snapshot(self._uow, scenario)

    async def create_run(self, body: SimulationSessionCreateRequest, user: User) -> SimulationSessionResponse:
        """Create a new simulation run with frozen scenario and LLM configuration snapshots."""
        backend = body.orchestrator_backend or settings.ORCHESTRATOR_BACKEND
        if backend == OrchestratorBackend.LANGGRAPH:
            raise HTTPException(
                status_code=400,
                detail="LangGraph orchestrator backend has been retired; use 'adk'",
            )
        if backend == OrchestratorBackend.ADK and not settings.ALLOW_ADK_ORCHESTRATOR:
            raise HTTPException(status_code=400, detail="ADK orchestrator backend is not enabled")

        user_id = _require_id(user.id, "User")
        scenario = await self._require_accessible_scenario(body.scenario_id, user_id)
        scenario_id = _require_id(scenario.id, "Scenario")

        snapshot = await self._build_scenario_snapshot(scenario)
        llm_snapshot = await self._uow.agent_llm_config.get_config_snapshot()

        run = SimulationSession(
            id=str(uuid.uuid4()),
            user_id=user_id,
            scenario_id=scenario_id,
            mode=body.mode,
            scenario_snapshot=snapshot,
            orchestrator_backend=backend,
            research_subject_id=compute_research_subject_id(user_id),
            app_version=settings.APP_VERSION,
            prompt_template_version=settings.PROMPT_TEMPLATE_VERSION,
            resolved_llm_config=llm_snapshot,
        )
        created = await self._uow.simulation_sessions.create_run(run)

        if scenario.whiteboard_enabled:
            await self._uow.simulation_sessions.init_whiteboard_state(created.id, scenario.initial_whiteboard_state)

        return _to_response(created)

    async def list_runs(
        self,
        user: User,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SimulationSessionSummaryResponse]:
        """List lightweight summaries for simulation runs owned by ``user``."""
        user_id = _require_id(user.id, "User")
        runs = await self._uow.simulation_sessions.list_runs_for_user(user_id, limit=limit, offset=offset)
        return [_to_summary_response(run) for run in runs]

    async def get_run(self, run_id: str, user: User) -> SimulationSessionResponse:
        """Fetch a single simulation run owned by ``user``."""
        user_id = _require_id(user.id, "User")
        return _to_response(await self._get_owned_run(run_id, user_id))

    async def delete_run(self, run_id: str, user: User) -> DeleteSimulationSessionResponse:
        """Delete a simulation run owned by ``user`` (cascades child records)."""
        user_id = _require_id(user.id, "User")
        run = await self._get_owned_run(run_id, user_id)
        await self._uow.simulation_sessions.delete_run(run)
        return DeleteSimulationSessionResponse(message="Simulation session deleted successfully")
