"""Simulation practice run API endpoints decoupled from login auth sessions."""

import base64
import binascii
import uuid
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response, StreamingResponse
from google.adk.artifacts import BaseArtifactService

from app.api.v1.auth import get_current_user_from_any_token
from app.api.v1.deps import (
    SummaryFeedbackGenerator,
    assert_scenario_access,
    get_artifact_service,
    get_classroom_orchestrator,
    get_database_service,
    get_summary_feedback_generator,
    get_text_to_speech_service,
    get_uow,
)
from app.core.adk.summary_feedback import SessionSummaryRequest
from app.core.config import compute_research_subject_id, settings
from app.core.domain import WhiteboardContext
from app.core.limiter import limiter
from app.core.protocols import ClassroomOrchestrator, TextToSpeech
from app.core.whiteboard.artifacts import load_whiteboard_snapshot
from app.core.whiteboard.engine import apply_board_ops, simplify_freehand_strokes
from app.core.whiteboard.narrator import narrate_board
from app.models.scenario import Scenario
from app.models.simulation import OrchestratorBackend, SimulationSession
from app.models.user import User
from app.schemas.simulation import (
    DeleteSimulationSessionResponse,
    ExportFormat,
    ResearchExportResponse,
    SessionInlineFeedbackItem,
    SessionMessageItem,
    SessionMessagesResponse,
    SessionSummaryFeedbackResponse,
    SessionTurnRequest,
    SimulationSessionCreateRequest,
    SimulationSessionResponse,
    WhiteboardStateResponse,
)
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import TurnLeaseResult, TurnLeaseState
from app.services.database.uow import UnitOfWork
from app.services.research_export import build_export_zip, build_research_export, render_export_csv
from app.services.session_cleanup import cascade_delete_simulation_run
from app.services.session_turn import SessionTurnParams, execute_session_turn_events, stream_with_heartbeats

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
    backend = body.orchestrator_backend or OrchestratorBackend(settings.ORCHESTRATOR_BACKEND)

    run = SimulationSession(
        id=str(uuid.uuid4()),
        user_id=user.id,
        scenario_id=scenario.id,
        mode=body.mode,
        scenario_snapshot=snapshot,
        orchestrator_backend=backend,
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
    orchestrator: ClassroomOrchestrator = Depends(get_classroom_orchestrator),
    artifact_service: BaseArtifactService = Depends(get_artifact_service),
) -> DeleteSimulationSessionResponse:
    """Delete a simulation run across artifacts, ADK session history, and Postgres."""
    assert user.id is not None  # noqa: S101
    run = await _get_owned_run(uow, run_id, user.id)
    result = await cascade_delete_simulation_run(
        run=run,
        uow=uow,
        orchestrator=orchestrator,
        artifact_service=artifact_service,
    )
    return DeleteSimulationSessionResponse(
        message="Simulation session deleted successfully",
        deleted_artifacts=result.deleted_artifacts,
        adk_session_cleared=result.adk_session_cleared,
    )


_MAX_TURN_AUDIO_BYTES = 10 * 1024 * 1024
_MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024
_ALLOWED_SNAPSHOT_MIME_TYPES = frozenset({"image/webp", "image/jpeg", "image/png"})


@dataclass(frozen=True, slots=True)
class _TurnRouteDeps:
    """Bundled FastAPI dependencies for ``POST /{run_id}/turn`` (satisfies PLR0913)."""

    database_service: DatabaseService
    orchestrator: ClassroomOrchestrator
    tts_service: TextToSpeech
    artifact_service: BaseArtifactService


def _get_turn_route_deps(
    database_service: DatabaseService = Depends(get_database_service),
    orchestrator: ClassroomOrchestrator = Depends(get_classroom_orchestrator),
    tts_service: TextToSpeech = Depends(get_text_to_speech_service),
    artifact_service: BaseArtifactService = Depends(get_artifact_service),
) -> _TurnRouteDeps:
    """Resolve services injected into the SSE turn route."""
    return _TurnRouteDeps(
        database_service=database_service,
        orchestrator=orchestrator,
        tts_service=tts_service,
        artifact_service=artifact_service,
    )


def _decode_turn_audio(body: SessionTurnRequest) -> bytes | None:
    """Validate that a turn has text or valid base64 audio (<= 10 MB)."""
    if body.teacher_text and body.teacher_text.strip():
        return None
    if not body.audio_base64 or not body.audio_base64.strip():
        raise HTTPException(status_code=422, detail="Either teacher_text or audio_base64 must be provided")
    try:
        audio_bytes = base64.b64decode(body.audio_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="Invalid base64 audio payload")
    if not audio_bytes:
        raise HTTPException(status_code=422, detail="Decoded audio payload is empty")
    if len(audio_bytes) > _MAX_TURN_AUDIO_BYTES:
        raise HTTPException(status_code=422, detail="Audio payload exceeds maximum allowed size")
    return audio_bytes


@dataclass(frozen=True, slots=True)
class _PreparedTurn:
    """Output of short pre-LLM Tx 1 lease acquisition and whiteboard preview."""

    run: SimulationSession
    board_version: int
    lease: TurnLeaseResult
    audio_bytes: bytes | None
    snapshot_bytes: bytes | None
    whiteboard_context: WhiteboardContext | None


def _decode_snapshot_bytes(body: SessionTurnRequest) -> bytes | None:
    """Validate optional base64 whiteboard snapshot bytes (<= 2 MB, allowed MIME)."""
    if not body.snapshot_base64 or not body.snapshot_base64.strip():
        return None
    if body.snapshot_mime_type.lower() not in _ALLOWED_SNAPSHOT_MIME_TYPES:
        raise HTTPException(status_code=422, detail="Unsupported snapshot MIME type")
    try:
        raw = base64.b64decode(body.snapshot_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="Invalid base64 snapshot payload")
    if len(raw) > _MAX_SNAPSHOT_BYTES:
        raise HTTPException(status_code=422, detail="Snapshot exceeds maximum allowed size of 2 MB")
    return raw


def _build_preview_whiteboard_context(
    body: SessionTurnRequest,
    *,
    board_version: int,
    committed_elements: list[dict[str, object]],
    committed_strokes: list[dict[str, object]],
    snapshot_bytes: bytes | None,
) -> WhiteboardContext | None:
    """Build an in-memory narrated whiteboard preview for LLM inference without mutating DB."""
    if not (
        body.board_diff
        or body.freehand_strokes is not None
        or body.focused_element_id
        or snapshot_bytes
        or committed_elements
        or committed_strokes
    ):
        return None
    preview_elements = apply_board_ops(
        committed_elements,
        body.board_diff,
        actor_id="teacher",
        turn_index=board_version + 1,
    )
    preview_strokes = (
        simplify_freehand_strokes([s.model_dump(mode="json") for s in body.freehand_strokes])
        if body.freehand_strokes is not None
        else committed_strokes
    )
    diff_dicts = [action.model_dump(mode="json", exclude_none=True) for action in body.board_diff]
    narrated = narrate_board(
        preview_elements,
        current_turn_diff=diff_dicts,
        focused_element_id=body.focused_element_id,
        freehand_stroke_count=len(preview_strokes),
    )
    return WhiteboardContext(
        image_bytes=snapshot_bytes,
        image_mime_type=body.snapshot_mime_type.lower(),
        base_version=board_version,
        board_diff=diff_dicts,
        freehand_strokes=preview_strokes,
        freehand_changed=body.freehand_changed,
        focused_element_id=body.focused_element_id,
        narrated_board=narrated,
        current_elements=preview_elements,
    )


def _assert_within_session_caps(turn_count: int, total_tokens: int) -> None:
    """Reject new turns once per-session turn or token budgets are exhausted."""
    if turn_count >= settings.MAX_TURNS_PER_SESSION:
        raise HTTPException(
            status_code=429,
            detail=f"Session turn limit reached ({settings.MAX_TURNS_PER_SESSION} turns).",
        )
    if total_tokens >= settings.MAX_SESSION_TOTAL_TOKENS:
        raise HTTPException(
            status_code=429,
            detail=f"Session token budget reached ({settings.MAX_SESSION_TOTAL_TOKENS} tokens).",
        )


def _assert_board_version_matches(
    body: SessionTurnRequest,
    *,
    board_version: int,
    elements: list[dict[str, object]],
    strokes: list[dict[str, object]],
) -> None:
    """Raise ``409 Conflict`` when the client whiteboard version is stale."""
    if body.base_version is not None and body.base_version != board_version:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Whiteboard version conflict.",
                "board_version": board_version,
                "elements": elements,
                "freehand_strokes": strokes,
            },
        )


async def _prepare_turn_lease(
    database_service: DatabaseService,
    run_id: str,
    user_id: int,
    body: SessionTurnRequest,
) -> _PreparedTurn:
    """Run short Tx 1 validating input, ownership, backend pinning, caps, version, and lease."""
    audio_bytes = _decode_turn_audio(body)
    snapshot_bytes = _decode_snapshot_bytes(body)

    async with database_service.unit_of_work() as uow:
        run = await _get_owned_run(uow, run_id, user_id)
        scenario = assert_scenario_access(await uow.scenarios.get_scenario(run.scenario_id), user_id)
        if str(run.orchestrator_backend) != OrchestratorBackend.ADK.value:
            raise HTTPException(
                status_code=409,
                detail="This simulation session is pinned to a non-ADK orchestrator backend.",
            )
        wb_state = await uow.simulation_sessions.get_whiteboard_state(run_id)
        board_version = wb_state.board_version if wb_state is not None else 0
        elements = list(wb_state.elements or []) if wb_state is not None else []
        strokes = list(wb_state.freehand_strokes or []) if wb_state is not None else []

        lease = await uow.simulation_sessions.acquire_turn_lease(
            run_id,
            body.turn_id,
            lease_seconds=settings.TURN_LEASE_TTL_SECONDS,
        )
        if lease.state == TurnLeaseState.ACQUIRED:
            turn_count, total_tokens = await uow.simulation_sessions.get_session_usage_totals(run_id)
            _assert_within_session_caps(turn_count, total_tokens)
            _assert_board_version_matches(body, board_version=board_version, elements=elements, strokes=strokes)

    if lease.state == TurnLeaseState.IN_PROGRESS:
        raise HTTPException(status_code=409, detail="Turn is already in progress.")

    whiteboard_ctx = (
        _build_preview_whiteboard_context(
            body,
            board_version=board_version,
            committed_elements=elements,
            committed_strokes=strokes,
            snapshot_bytes=snapshot_bytes,
        )
        if scenario.whiteboard_enabled
        else None
    )
    return _PreparedTurn(
        run=run,
        board_version=board_version,
        lease=lease,
        audio_bytes=audio_bytes,
        snapshot_bytes=snapshot_bytes,
        whiteboard_context=whiteboard_ctx,
    )


@router.post(
    "/{run_id}/turn",
    responses={
        200: {
            "description": "Server-Sent Events stream of classroom turn events.",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def stream_session_turn(
    run_id: str,
    body: SessionTurnRequest,
    user: User = Depends(get_current_user_from_any_token),
    deps: _TurnRouteDeps = Depends(_get_turn_route_deps),
) -> StreamingResponse:
    """Execute or replay an ADK classroom turn over Server-Sent Events."""
    assert user.id is not None  # noqa: S101
    prepared = await _prepare_turn_lease(deps.database_service, run_id, user.id, body)
    params = SessionTurnParams(
        run_id=run_id,
        user_id=user.id,
        scenario_id=prepared.run.scenario_id,
        body=body,
        board_version=prepared.board_version,
        lease=prepared.lease,
        audio_bytes=prepared.audio_bytes,
        snapshot_bytes=prepared.snapshot_bytes,
        whiteboard_context=prepared.whiteboard_context,
        artifact_service=deps.artifact_service,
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
async def get_session_messages(
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
    orchestrator: ClassroomOrchestrator = Depends(get_classroom_orchestrator),
) -> SessionMessagesResponse:
    """Return ADK conversation messages, inline coaching notes, and board version."""
    assert user.id is not None  # noqa: S101
    run = await _get_owned_run(uow, run_id, user.id)
    assert_scenario_access(await uow.scenarios.get_scenario(run.scenario_id), user.id)
    board_version = await uow.simulation_sessions.get_whiteboard_version(run_id)
    snapshot = await orchestrator.get_session_snapshot(run_id, user.id)
    return SessionMessagesResponse(
        run_id=run_id,
        board_version=board_version,
        messages=[SessionMessageItem(**msg) for msg in snapshot.get("messages", [])],
        inline_feedback=[SessionInlineFeedbackItem(**item) for item in snapshot.get("inline_feedback", [])],
    )


@router.post("/{run_id}/summary-feedback", response_model=SessionSummaryFeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["summary_feedback"][0])
async def create_session_summary_feedback(
    request: Request,
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    database_service: DatabaseService = Depends(get_database_service),
    orchestrator: ClassroomOrchestrator = Depends(get_classroom_orchestrator),
    summary_generator: SummaryFeedbackGenerator = Depends(get_summary_feedback_generator),
) -> SessionSummaryFeedbackResponse:
    """Generate unified summary feedback reading directly from server-side ADK events."""
    del request
    assert user.id is not None  # noqa: S101
    async with database_service.unit_of_work() as uow:
        run = await _get_owned_run(uow, run_id, user.id)
        assert_scenario_access(await uow.scenarios.get_scenario(run.scenario_id), user.id)
        scenario_id = run.scenario_id

    snapshot = await orchestrator.get_session_snapshot(run_id, user.id)
    summary_request = SessionSummaryRequest(
        run_id=run_id,
        scenario_id=scenario_id,
        messages=list(snapshot.get("messages", [])),
        inline_feedback=list(snapshot.get("inline_feedback", [])),
    )
    summary = await summary_generator(summary_request, database_service=database_service)
    return SessionSummaryFeedbackResponse(run_id=run_id, summary_feedback=summary)


@router.get("/{run_id}/whiteboard", response_model=WhiteboardStateResponse)
async def get_session_whiteboard(
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
) -> WhiteboardStateResponse:
    """Return authoritative whiteboard state and deterministic narrator summary."""
    assert user.id is not None  # noqa: S101
    await _get_owned_run(uow, run_id, user.id)
    state = await uow.simulation_sessions.get_whiteboard_state(run_id)
    if state is None:
        return WhiteboardStateResponse(
            run_id=run_id,
            board_version=0,
            elements=[],
            freehand_strokes=[],
            narrated_board=narrate_board([]),
        )
    elements = list(state.elements or [])
    strokes = list(state.freehand_strokes or [])
    return WhiteboardStateResponse(
        run_id=run_id,
        board_version=state.board_version,
        elements=elements,
        freehand_strokes=strokes,
        narrated_board=narrate_board(elements, freehand_stroke_count=len(strokes)),
    )


@router.get("/{run_id}/artifacts/{turn_id}")
async def get_session_artifact(
    run_id: str,
    turn_id: str,
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
    artifact_service: BaseArtifactService = Depends(get_artifact_service),
) -> Response:
    """Stream a private whiteboard snapshot through an ownership-checked FastAPI proxy."""
    assert user.id is not None  # noqa: S101
    run = await _get_owned_run(uow, run_id, user.id)
    filename = await uow.simulation_sessions.find_artifact_key_for_turn(run_id, turn_id)
    if not filename:
        raise HTTPException(status_code=404, detail="Artifact not found for this turn")
    loaded = await load_whiteboard_snapshot(
        artifact_service,
        user_id=run.user_id,
        run_id=run_id,
        filename=filename,
    )
    if loaded is None:
        raise HTTPException(status_code=404, detail="Artifact bytes not found")
    data, mime_type = loaded
    return Response(
        content=data,
        media_type=mime_type,
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get(
    "/{run_id}/export",
    response_model=ResearchExportResponse,
    responses={
        200: {
            "content": {
                "application/json": {},
                "text/csv": {"schema": {"type": "string"}},
                "application/zip": {"schema": {"type": "string", "format": "binary"}},
            }
        }
    },
)
async def export_simulation_session(
    run_id: str,
    format: ExportFormat = ExportFormat.JSON,
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
    orchestrator: ClassroomOrchestrator = Depends(get_classroom_orchestrator),
    artifact_service: BaseArtifactService = Depends(get_artifact_service),
) -> ResearchExportResponse | Response:
    """Export paired turn-by-turn IRB-safe research data as JSON, CSV, or offline ZIP."""
    assert user.id is not None  # noqa: S101
    run = await _get_owned_run(uow, run_id, user.id)
    history = await uow.simulation_sessions.list_whiteboard_history(run_id)
    snapshot = await orchestrator.get_session_snapshot(run_id, user.id)
    export = build_research_export(
        run,
        messages=list(snapshot.get("messages", [])),
        inline_feedback=list(snapshot.get("inline_feedback", [])),
        whiteboard_history=history,
    )
    if format == ExportFormat.CSV:
        return Response(
            content=render_export_csv(export),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{run_id}_export.csv"'},
        )
    if format == ExportFormat.ZIP:
        archive = await build_export_zip(export, artifact_service=artifact_service, user_id=run.user_id)
        return Response(
            content=archive,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{run_id}_export.zip"'},
        )
    return export
