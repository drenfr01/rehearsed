"""Simulation practice run API endpoints decoupled from login auth sessions."""

import base64
import binascii
import re
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response, StreamingResponse
from google.adk.artifacts import BaseArtifactService

from app.api.v1.deps import (
    SummaryFeedbackDeps,
    TurnExecutionDeps,
    assert_scenario_access,
    get_artifact_service,
    get_classroom_orchestrator,
    get_current_user_from_any_token,
    get_database_service,
    get_simulation_session_service,
    get_summary_feedback_deps,
    get_turn_execution_deps,
    get_uow,
)
from app.core.adk.live_orchestrator import safe_agent_name
from app.core.adk.summary_feedback import SessionSummaryRequest
from app.core.config import settings
from app.core.domain import WhiteboardContext
from app.core.limiter import limiter
from app.core.protocols import ClassroomOrchestrator
from app.core.whiteboard.artifacts import load_whiteboard_snapshot
from app.core.whiteboard.engine import apply_board_ops, simplify_freehand_strokes
from app.core.whiteboard.narrator import narrate_board
from app.core.whiteboard.schemas import FreehandStroke, WhiteboardElement
from app.models.agent_llm_config import AgentType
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
    SimulationSessionSummaryResponse,
    WhiteboardStateResponse,
)
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import TurnLeaseResult, TurnLeaseState
from app.services.database.uow import UnitOfWork
from app.services.research_export import build_export_zip, build_research_export, render_export_csv
from app.services.session_cleanup import cascade_delete_simulation_run
from app.services.session_turn import SessionTurnParams, execute_session_turn_events, stream_with_heartbeats
from app.services.simulation_session_service import SimulationSessionService
from app.services.whiteboard_service import SnapshotDecodeError, decode_whiteboard_snapshot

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
    uow: UnitOfWork = Depends(get_uow),
    orchestrator: ClassroomOrchestrator = Depends(get_classroom_orchestrator),
    artifact_service: BaseArtifactService = Depends(get_artifact_service),
) -> DeleteSimulationSessionResponse:
    """Delete a simulation run across artifacts, ADK session history, and Postgres."""
    user_id = _require_user_id(user)
    run = await _get_owned_run_with_access(uow, run_id, user_id)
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
_SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _safe_export_filename(run_id: str, ext: str) -> str:
    """Sanitize ``run_id`` for safe ``Content-Disposition`` attachment filenames."""
    clean = _SAFE_FILENAME_RE.sub("_", run_id.strip()).strip("_") or "session"
    return f"{clean}_export.{ext}"


def _is_whiteboard_enabled(run: SimulationSession) -> bool:
    """Resolve ``whiteboard_enabled`` from the run's frozen scenario snapshot."""
    snap_scenario = (run.scenario_snapshot or {}).get("scenario")
    if isinstance(snap_scenario, dict):
        return bool(snap_scenario.get("whiteboard_enabled", False))
    return False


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


@dataclass(frozen=True, slots=True)
class _PreparedTurn:
    """Output of short pre-LLM Tx 1 lease acquisition, TTS model lookup, and whiteboard preview."""

    run: SimulationSession
    board_version: int
    lease: TurnLeaseResult
    audio_bytes: bytes | None
    snapshot_bytes: bytes | None
    whiteboard_context: WhiteboardContext | None
    tts_model_name: str | None = None


def _decode_snapshot_bytes(body: SessionTurnRequest) -> bytes | None:
    """Validate optional base64 whiteboard snapshot bytes via the shared whiteboard decoder."""
    try:
        raw, _ = decode_whiteboard_snapshot(body.snapshot_base64, body.snapshot_mime_type)
    except SnapshotDecodeError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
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
    """Run short Tx 1 validating input, ownership, backend pinning, caps, version, lease, and TTS model."""
    audio_bytes = _decode_turn_audio(body)
    snapshot_bytes = _decode_snapshot_bytes(body)

    async with database_service.unit_of_work() as uow:
        run = await _get_owned_run_with_access(uow, run_id, user_id)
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
        tts_model_name = await uow.agent_llm_config.get_model_name_for_agent(AgentType.TTS)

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
        if _is_whiteboard_enabled(run)
        else None
    )
    return _PreparedTurn(
        run=run,
        board_version=board_version,
        lease=lease,
        audio_bytes=audio_bytes,
        snapshot_bytes=snapshot_bytes,
        whiteboard_context=whiteboard_ctx,
        tts_model_name=tts_model_name,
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
    prepared = await _prepare_turn_lease(deps.database_service, run_id, user_id, body)
    params = SessionTurnParams(
        run_id=run_id,
        user_id=user_id,
        scenario_id=_snapshot_scenario_id(prepared.run),
        body=body,
        board_version=prepared.board_version,
        lease=prepared.lease,
        audio_bytes=prepared.audio_bytes,
        snapshot_bytes=prepared.snapshot_bytes,
        whiteboard_context=prepared.whiteboard_context,
        artifact_service=deps.artifact_service,
        tts_model_name=prepared.tts_model_name,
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


@router.get("/{run_id}/whiteboard", response_model=WhiteboardStateResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_session_whiteboard"][0])
async def get_session_whiteboard(
    request: Request,
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    database_service: DatabaseService = Depends(get_database_service),
) -> WhiteboardStateResponse:
    """Return authoritative whiteboard state and deterministic narrator summary."""
    user_id = _require_user_id(user)
    async with database_service.unit_of_work() as uow:
        await _get_owned_run_with_access(uow, run_id, user_id)
        state = await uow.simulation_sessions.get_whiteboard_state(run_id)
        if state is None:
            return WhiteboardStateResponse(
                run_id=run_id,
                board_version=0,
                elements=[],
                freehand_strokes=[],
                narrated_board=narrate_board([]),
            )
        board_version = state.board_version
        elements = list(state.elements or [])
        strokes = list(state.freehand_strokes or [])
    return WhiteboardStateResponse(
        run_id=run_id,
        board_version=board_version,
        elements=[WhiteboardElement.model_validate(el) for el in elements],
        freehand_strokes=[FreehandStroke.model_validate(st) for st in strokes],
        narrated_board=narrate_board(elements, freehand_stroke_count=len(strokes)),
    )


@router.get("/{run_id}/artifacts/{turn_id}")
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_session_artifact"][0])
async def get_session_artifact(
    request: Request,
    run_id: str,
    turn_id: str,
    user: User = Depends(get_current_user_from_any_token),
    database_service: DatabaseService = Depends(get_database_service),
    artifact_service: BaseArtifactService = Depends(get_artifact_service),
) -> Response:
    """Stream a private whiteboard snapshot through an ownership-checked FastAPI proxy."""
    user_id = _require_user_id(user)
    # Close DB Tx before calling GCS artifact storage so pool connections are never held over I/O.
    async with database_service.unit_of_work() as uow:
        run = await _get_owned_run_with_access(uow, run_id, user_id)
        owner_id = run.user_id
        filename = await uow.simulation_sessions.find_artifact_key_for_turn(run_id, turn_id)
    if not filename:
        raise HTTPException(status_code=404, detail="Artifact not found for this turn")
    loaded = await load_whiteboard_snapshot(
        artifact_service,
        user_id=owner_id,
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
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["export_simulation_session"][0])
async def export_simulation_session(
    request: Request,
    run_id: str,
    format: ExportFormat = ExportFormat.JSON,
    user: User = Depends(get_current_user_from_any_token),
    deps: TurnExecutionDeps = Depends(get_turn_execution_deps),
) -> ResearchExportResponse | Response:
    """Export paired turn-by-turn IRB-safe research data as JSON, CSV, or offline ZIP."""
    user_id = _require_user_id(user)
    # Close DB Tx before calling ADK session service and GCS artifact storage.
    async with deps.database_service.unit_of_work() as uow:
        run = await _get_owned_run_with_access(uow, run_id, user_id)
        history = await uow.simulation_sessions.list_whiteboard_history(run_id)
    snapshot = await deps.orchestrator.get_session_snapshot(run_id, user_id)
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
            headers={"Content-Disposition": f'attachment; filename="{_safe_export_filename(run_id, "csv")}"'},
        )
    if format == ExportFormat.ZIP:
        archive = await build_export_zip(export, artifact_service=deps.artifact_service, user_id=run.user_id)
        return Response(
            content=archive,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{_safe_export_filename(run_id, "zip")}"'},
        )
    return export
