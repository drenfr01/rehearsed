"""Simulation practice run API endpoints decoupled from login auth sessions."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.v1.auth import get_current_user_from_any_token
from app.api.v1.deps import assert_scenario_access, get_uow
from app.core.config import compute_research_subject_id, settings
from app.models.scenario import Scenario
from app.models.simulation import SimulationSession
from app.models.user import User
from app.schemas.simulation import (
    DeleteSimulationSessionResponse,
    SimulationSessionCreateRequest,
    SimulationSessionResponse,
)
from app.services.database.uow import UnitOfWork

router = APIRouter()


def _to_response(run: SimulationSession) -> SimulationSessionResponse:
    """Map a SimulationSession ORM instance to its response DTO."""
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


async def _build_scenario_snapshot(uow: UnitOfWork, scenario: Scenario) -> dict[str, object]:
    """Capture an immutable snapshot of a scenario, its agents, and its feedback configs."""
    assert scenario.id is not None  # noqa: S101
    agents = await uow.agents.get_agents_by_scenario(scenario.id)
    inline_fb = await uow.feedback.get_feedback_by_type("inline", scenario.id)
    summary_fb = await uow.feedback.get_feedback_by_type("summary", scenario.id)

    return {
        "scenario": {
            "id": scenario.id,
            "name": scenario.name,
            "description": scenario.description,
            "overview": scenario.overview,
            "system_instructions": scenario.system_instructions,
            "initial_prompt": scenario.initial_prompt,
            "teaching_objectives": scenario.teaching_objectives or "",
            "whiteboard_enabled": scenario.whiteboard_enabled,
            "in_the_moment_feedback_enabled": scenario.in_the_moment_feedback_enabled,
            "initial_whiteboard_state": scenario.initial_whiteboard_state,
            "representation_rules": scenario.representation_rules,
        },
        "agents": [
            {
                "id": a.id,
                "name": a.name,
                "personality": a.agent_personality.personality_description if a.agent_personality else "",
                "voice": a.voice.voice_name if a.voice else "",
                "display_text_color": a.display_text_color,
                "objective": a.objective,
                "instructions": a.instructions,
                "constraints": a.constraints,
                "context": a.context,
            }
            for a in agents
        ],
        "feedback": {
            "inline": inline_fb.model_dump(mode="json") if inline_fb is not None else None,
            "summary": summary_fb.model_dump(mode="json") if summary_fb is not None else None,
        },
    }


async def _get_owned_run(uow: UnitOfWork, run_id: str, user_id: int) -> SimulationSession:
    """Load a run and enforce ownership (404 if missing, 403 if owned by another user)."""
    run = await uow.simulation_sessions.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Simulation session not found")
    if run.user_id != user_id:
        raise HTTPException(status_code=403, detail="Access denied to this simulation session")
    return run


@router.post("", response_model=SimulationSessionResponse, status_code=status.HTTP_201_CREATED)
async def create_simulation_session(
    body: SimulationSessionCreateRequest,
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
) -> SimulationSessionResponse:
    """Create a new simulation run with frozen scenario and LLM configuration snapshots."""
    assert user.id is not None  # noqa: S101
    scenario = assert_scenario_access(await uow.scenarios.get_scenario(body.scenario_id), user.id)
    assert scenario.id is not None  # noqa: S101

    snapshot = await _build_scenario_snapshot(uow, scenario)
    llm_snapshot = await uow.agent_llm_config.get_all_configs_with_models()

    run = SimulationSession(
        id=str(uuid.uuid4()),
        user_id=user.id,
        scenario_id=scenario.id,
        mode=body.mode,
        scenario_snapshot=snapshot,
        orchestrator_backend=body.orchestrator_backend,
        research_subject_id=compute_research_subject_id(user.id),
        app_version=settings.APP_VERSION,
        prompt_template_version=settings.PROMPT_TEMPLATE_VERSION,
        resolved_llm_config=llm_snapshot,
    )
    created = await uow.simulation_sessions.create_run(run)

    if scenario.whiteboard_enabled:
        await uow.simulation_sessions.init_whiteboard_state(created.id, scenario.initial_whiteboard_state)

    return _to_response(created)


@router.get("", response_model=list[SimulationSessionResponse])
async def list_simulation_sessions(
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
) -> list[SimulationSessionResponse]:
    """List simulation runs owned by the authenticated user."""
    assert user.id is not None  # noqa: S101
    runs = await uow.simulation_sessions.list_runs_for_user(user.id)
    return [_to_response(r) for r in runs]


@router.get("/{run_id}", response_model=SimulationSessionResponse)
async def get_simulation_session(
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
) -> SimulationSessionResponse:
    """Fetch a single simulation run owned by the authenticated user."""
    assert user.id is not None  # noqa: S101
    run = await _get_owned_run(uow, run_id, user.id)
    return _to_response(run)


@router.delete("/{run_id}", response_model=DeleteSimulationSessionResponse)
async def delete_simulation_session(
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
) -> DeleteSimulationSessionResponse:
    """Delete a simulation run owned by the authenticated user (cascades child records)."""
    assert user.id is not None  # noqa: S101
    run = await _get_owned_run(uow, run_id, user.id)
    await uow.simulation_sessions.delete_run(run)
    return DeleteSimulationSessionResponse(message="Simulation session deleted successfully")
