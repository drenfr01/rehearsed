"""Simulation practice run API endpoints decoupled from login auth sessions."""

import base64
import binascii
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from app.api.v1.deps import (
    SummaryFeedbackDeps,
    TurnExecutionDeps,
    assert_scenario_access,
    get_classroom_orchestrator,
    get_current_user_from_any_token,
    get_database_service,
    get_simulation_session_service,
    get_summary_feedback_deps,
    get_turn_execution_deps,
)
from app.core.adk.live_orchestrator import safe_agent_name
from app.core.adk.summary_feedback import SessionSummaryRequest
from app.core.config import settings
from app.core.limiter import limiter
from app.core.protocols import ClassroomOrchestrator
from app.models.agent_llm_config import AgentType
from app.models.simulation import OrchestratorBackend, SimulationSession
from app.models.user import User
from app.schemas.simulation import (
    DeleteSimulationSessionResponse,
    SessionInlineFeedbackItem,
    SessionMessageItem,
    SessionMessagesResponse,
    SessionSummaryFeedbackResponse,
    SessionTurnRequest,
    SimulationSessionCreateRequest,
    SimulationSessionResponse,
    SimulationSessionSummaryResponse,
)
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import TurnLeaseResult, TurnLeaseState
from app.services.database.uow import UnitOfWork
from app.services.session_turn import SessionTurnParams, execute_session_turn_events, stream_with_heartbeats
from app.services.simulation_session_service import SimulationSessionService

router = APIRouter()


def _require_user_id(user: User) -> int:
    """Return authenticated user ID or raise 401 when unexpectedly missing."""
    if user.id is None:
        raise HTTPException(status_code=401, detail="Invalid authentication credentials")
    return user.id


def _snapshot_scenario_id(run: SimulationSession) -> int:
    """Resolve scenario ID from the live FK or frozen ``scenario_snapshot``."""
    if run.scenario_id is not None:
        return run.scenario_id
    snap_scenario = (run.scenario_snapshot or {}).get("scenario")
    if isinstance(snap_scenario, dict) and snap_scenario.get("id") is not None:
        return int(snap_scenario["id"])
    return 0


def _snapshot_student_names(run: SimulationSession) -> dict[str, str]:
    """Build ``agent_id / live_agent_name -> display_name`` mapping from a run's frozen snapshot."""
    agents = (run.scenario_snapshot or {}).get("agents")
    if not isinstance(agents, list):
        return {}
    names: dict[str, str] = {}
    for agent in agents:
        if not isinstance(agent, dict) or not agent.get("id") or not agent.get("name"):
            continue
        display_name = str(agent["name"])
        names[str(agent["id"])] = display_name
        names.setdefault(safe_agent_name(display_name), display_name)
    return names


async def _get_owned_run_with_access(uow: UnitOfWork, run_id: str, user_id: int) -> SimulationSession:
    """Load run, verify ownership, and verify live scenario access when still linked."""
    run = await uow.simulation_sessions.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Simulation session not found")
    if run.user_id != user_id:
        raise HTTPException(status_code=403, detail="Access denied to this simulation session")
    if run.scenario_id is not None:
        scenario = await uow.scenarios.get_scenario(run.scenario_id)
        if scenario is not None:
            assert_scenario_access(scenario, user_id)
    return run


@router.post("", response_model=SimulationSessionResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_simulation_session"][0])
async def create_simulation_session(
    request: Request,
    body: SimulationSessionCreateRequest,
    user: User = Depends(get_current_user_from_any_token),
    service: SimulationSessionService = Depends(get_simulation_session_service),
) -> SimulationSessionResponse:
    """Create a new simulation run with frozen scenario and LLM configuration snapshots."""
    return await service.create_run(body, user)


@router.get("", response_model=list[SimulationSessionSummaryResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["list_simulation_sessions"][0])
async def list_simulation_sessions(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200, description="Maximum number of runs to return"),
    offset: int = Query(default=0, ge=0, description="Number of runs to skip"),
    user: User = Depends(get_current_user_from_any_token),
    service: SimulationSessionService = Depends(get_simulation_session_service),
) -> list[SimulationSessionSummaryResponse]:
    """List paginated summaries of simulation runs owned by the authenticated user."""
    return await service.list_runs(user, limit=limit, offset=offset)


@router.get("/{run_id}", response_model=SimulationSessionResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_simulation_session"][0])
async def get_simulation_session(
    request: Request,
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    service: SimulationSessionService = Depends(get_simulation_session_service),
) -> SimulationSessionResponse:
    """Fetch a single simulation run owned by the authenticated user."""
    return await service.get_run(run_id, user)


@router.delete("/{run_id}", response_model=DeleteSimulationSessionResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_simulation_session"][0])
async def delete_simulation_session(
    request: Request,
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    service: SimulationSessionService = Depends(get_simulation_session_service),
) -> DeleteSimulationSessionResponse:
    """Delete a simulation run owned by the authenticated user (cascades child records)."""
    return await service.delete_run(run_id, user)


_MAX_TURN_AUDIO_BYTES = 10 * 1024 * 1024


def _decode_turn_audio(body: SessionTurnRequest) -> bytes | None:
    """Decode and validate an optional base64 audio payload (<= 10 MB)."""
    if not body.audio_base64:
        return None
    stripped = body.audio_base64.strip()
    if not stripped:
        return None
    try:
        audio_bytes = base64.b64decode(stripped, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="Invalid base64 audio payload")
    if not audio_bytes:
        raise HTTPException(status_code=422, detail="Decoded audio payload is empty")
    if len(audio_bytes) > _MAX_TURN_AUDIO_BYTES:
        raise HTTPException(status_code=422, detail="Audio payload exceeds maximum allowed size")
    return audio_bytes


async def _prepare_turn_lease(
    database_service: DatabaseService,
    run_id: str,
    user_id: int,
    body: SessionTurnRequest,
) -> tuple[SimulationSession, int, TurnLeaseResult, bytes | None, str | None]:
    """Run short Tx 1 validating input, ownership, backend pinning, turn lease, and TTS model."""
    audio_bytes = _decode_turn_audio(body)
    async with database_service.unit_of_work() as uow:
        run = await _get_owned_run_with_access(uow, run_id, user_id)
        if str(run.orchestrator_backend) != OrchestratorBackend.ADK.value:
            raise HTTPException(
                status_code=409,
                detail="This simulation session is pinned to a non-ADK orchestrator backend.",
            )
        lease = await uow.simulation_sessions.acquire_turn_lease(
            run_id,
            body.turn_id,
            lease_seconds=settings.TURN_LEASE_TTL_SECONDS,
        )
        board_version = await uow.simulation_sessions.get_whiteboard_version(run_id)
        tts_model_name = await uow.agent_llm_config.get_model_name_for_agent(AgentType.TTS)

    if lease.state == TurnLeaseState.IN_PROGRESS:
        raise HTTPException(status_code=409, detail="Turn is already in progress.")
    return run, board_version, lease, audio_bytes, tts_model_name


@router.post(
    "/{run_id}/turn",
    responses={
        200: {
            "description": "Server-Sent Events stream of classroom turn events.",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["stream_session_turn"][0])
async def stream_session_turn(
    request: Request,
    run_id: str,
    body: SessionTurnRequest,
    user: User = Depends(get_current_user_from_any_token),
    deps: TurnExecutionDeps = Depends(get_turn_execution_deps),
) -> StreamingResponse:
    """Execute or replay an ADK classroom turn over Server-Sent Events."""
    user_id = _require_user_id(user)
    run, board_version, lease, audio_bytes, tts_model_name = await _prepare_turn_lease(
        deps.database_service, run_id, user_id, body
    )
    params = SessionTurnParams(
        run_id=run_id,
        user_id=user_id,
        scenario_id=_snapshot_scenario_id(run),
        body=body,
        board_version=board_version,
        lease=lease,
        audio_bytes=audio_bytes,
        tts_model_name=tts_model_name,
    )
    event_source = execute_session_turn_events(
        params,
        orchestrator=deps.orchestrator,
        tts_service=deps.tts_service,
        database_service=deps.database_service,
    )
    return StreamingResponse(
        stream_with_heartbeats(event_source, heartbeat_interval=settings.SSE_HEARTBEAT_INTERVAL_SECONDS),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{run_id}/messages", response_model=SessionMessagesResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_session_messages"][0])
async def get_session_messages(
    request: Request,
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    database_service: DatabaseService = Depends(get_database_service),
    orchestrator: ClassroomOrchestrator = Depends(get_classroom_orchestrator),
) -> SessionMessagesResponse:
    """Return ADK conversation messages, inline coaching notes, and board version."""
    user_id = _require_user_id(user)
    # Close Tx 1 before calling orchestrator so we never hold two pool connections simultaneously.
    async with database_service.unit_of_work() as uow:
        await _get_owned_run_with_access(uow, run_id, user_id)
        board_version = await uow.simulation_sessions.get_whiteboard_version(run_id)

    snapshot: dict[str, Any] = await orchestrator.get_session_snapshot(run_id, user_id)
    return SessionMessagesResponse(
        run_id=run_id,
        board_version=board_version,
        messages=[SessionMessageItem(**msg) for msg in snapshot.get("messages", [])],
        inline_feedback=[SessionInlineFeedbackItem(**item) for item in snapshot.get("inline_feedback", [])],
    )


@router.post("/{run_id}/summary-feedback", response_model=SessionSummaryFeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_session_summary_feedback"][0])
async def create_session_summary_feedback(
    request: Request,
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    deps: SummaryFeedbackDeps = Depends(get_summary_feedback_deps),
) -> SessionSummaryFeedbackResponse:
    """Generate unified summary feedback reading directly from server-side ADK events."""
    user_id = _require_user_id(user)
    async with deps.database_service.unit_of_work() as uow:
        run = await _get_owned_run_with_access(uow, run_id, user_id)
        scenario_id = run.scenario_id
        scenario_snapshot = dict(run.scenario_snapshot or {})
        research_subject_id = run.research_subject_id
        student_names = _snapshot_student_names(run)

    snapshot = await deps.orchestrator.get_session_snapshot(run_id, user_id)
    summary_request = SessionSummaryRequest(
        run_id=run_id,
        scenario_id=scenario_id,
        messages=list(snapshot.get("messages", [])),
        inline_feedback=list(snapshot.get("inline_feedback", [])),
        scenario_snapshot=scenario_snapshot,
        research_subject_id=research_subject_id,
        student_names=student_names,
    )
    summary = await deps.summary_generator(
        summary_request,
        database_service=deps.database_service,
        client=deps.genai_client,
    )
    return SessionSummaryFeedbackResponse(run_id=run_id, summary_feedback=summary)
