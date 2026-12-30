"""Structured-concurrency service and WebSocket bridge for 1-on-1 Gemini Live sessions."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from google.adk.agents import LiveRequestQueue
from google.adk.artifacts import BaseArtifactService
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from websockets.exceptions import ConnectionClosed

from app.core.adk.live_orchestrator import ADKLiveOrchestrator, LiveSessionSpec
from app.core.adk.prompts import OneOnOnePromptParams, build_one_on_one_system_prompt
from app.core.adk.snapshot import _map_agent_configs
from app.core.adk.types import AgentRuntimeConfig, resolve_agent_config
from app.core.config import compute_research_subject_id, settings
from app.core.logging import logger
from app.core.whiteboard.artifacts import save_whiteboard_snapshot
from app.core.whiteboard.engine import simplify_freehand_strokes
from app.core.whiteboard.schemas import FreehandStroke, WhiteboardAction
from app.models.agent import Agent, AgentVoice, VoiceType
from app.models.agent_llm_config import AgentType
from app.models.scenario import Scenario
from app.models.simulation import OrchestratorBackend, SimulationMode, SimulationSession
from app.services.database.base import DatabaseService
from app.services.database.live_connection import LiveLeaseLimits, LiveLeaseStatus
from app.services.database.simulation_session import TeacherBoardUpdate
from app.services.database.uow import UnitOfWork
from app.services.simulation_session_service import build_scenario_snapshot
from app.services.voice_design import is_custom_voice_id
from app.services.whiteboard_service import (
    SnapshotDecodeError,
    commit_board_turn_with_payload,
    decode_whiteboard_snapshot,
)

WS_CLOSE_AUTH = 4001
WS_CLOSE_ORIGIN = 4003
WS_CLOSE_TIMEOUT = 4008
WS_CLOSE_TOO_LARGE = 4009
WS_CLOSE_RATE_LIMIT = 4029
_DEFAULT_VOICE = "Aoede"
_DEFAULT_INITIAL_PROMPT = "Hi, I'm the teacher. Please introduce yourself briefly."
_PCM_INPUT_MIME_TYPE = "audio/pcm;rate=16000"


@dataclass(frozen=True, slots=True)
class LiveSessionDeps:
    """Bundled runtime dependencies injected into ``LiveSessionBridge``."""

    db: DatabaseService
    live_orchestrator: ADKLiveOrchestrator
    artifact_service: BaseArtifactService
    spec: LiveSessionSpec
    connection_id: str


@dataclass(frozen=True, slots=True)
class _TeacherBoardLiveUpdate:
    """Bundled board narration and optional snapshot forwarded to an active Live stream."""

    board_version: int
    narrated_board: str
    op_count: int
    freehand_changed: bool
    snapshot_bytes: bytes | None
    snapshot_mime: str


@dataclass(slots=True)
class _LiveSessionState:
    """Mutable per-connection activity timestamps, resumption handle, and close state."""

    started_at: float = field(default_factory=time.monotonic)
    last_activity_at: float = field(default_factory=time.monotonic)
    resumption_handle: str | None = None
    ended_reason: str | None = None
    logged_first_uplink_audio: bool = False

    def touch(self) -> None:
        """Record meaningful conversational activity (never raw silent PCM packets)."""
        self.last_activity_at = time.monotonic()


async def safe_close_ws(websocket: WebSocket, code: int, reason: str) -> None:
    """Close a WebSocket quietly, ignoring already-closed transport errors."""
    with contextlib.suppress(RuntimeError, WebSocketDisconnect):
        await websocket.close(code=code, reason=reason)


def _can_access_owned(owner_id: int | None, user_id: int) -> bool:
    """Return True if a global or user-owned record is accessible to ``user_id``."""
    return owner_id is None or owner_id == user_id


async def _resolve_or_create_run(
    uow: UnitOfWork,
    *,
    user_id: int,
    scenario: Scenario,
    requested_run_id: str | None,
) -> tuple[SimulationSession | None, str | None, str | None]:
    """Load an existing owned 1-on-1 run or create a new one with a full frozen snapshot."""
    if requested_run_id:
        run = await uow.simulation_sessions.get_run(requested_run_id)
        if run is None or run.user_id != user_id or run.scenario_id != scenario.id:
            return None, None, "Simulation session not found or access denied"
        if str(run.mode) != SimulationMode.ONE_ON_ONE.value:
            return None, None, "Simulation session is not a 1-on-1 live run"
        handle = await uow.live_connections.get_latest_resumption_handle(run.id)
        return run, handle, None

    snapshot = await build_scenario_snapshot(uow, scenario)
    llm_config = await uow.agent_llm_config.get_config_snapshot()
    run = SimulationSession(
        id=str(uuid.uuid4()),
        user_id=user_id,
        scenario_id=scenario.id,
        mode=SimulationMode.ONE_ON_ONE,
        scenario_snapshot=snapshot,
        orchestrator_backend=OrchestratorBackend.ADK,
        research_subject_id=compute_research_subject_id(user_id),
        app_version=settings.APP_VERSION,
        prompt_template_version=settings.PROMPT_TEMPLATE_VERSION,
        resolved_llm_config=llm_config,
    )
    created = await uow.simulation_sessions.create_run(run)
    if scenario.whiteboard_enabled:
        await uow.simulation_sessions.init_whiteboard_state(created.id, scenario.initial_whiteboard_state)
    return created, None, None


def _resolve_live_voice_name(agent_voice: AgentVoice | None) -> str:
    """Resolve a Live-compatible prebuilt voice name, falling back for custom TTS personas."""
    if agent_voice is None or not agent_voice.voice_name.strip():
        return _DEFAULT_VOICE
    voice_name = agent_voice.voice_name.strip()
    is_custom = agent_voice.voice_type == VoiceType.PROMPTED.value or is_custom_voice_id(voice_name)
    if not is_custom:
        return voice_name
    fallback = (agent_voice.live_fallback_voice_name or "").strip()
    resolved = fallback if fallback and not is_custom_voice_id(fallback) else _DEFAULT_VOICE
    logger.info("live_custom_voice_fallback_applied", custom_voice_id=voice_name, fallback_voice=resolved)
    return resolved


def _assemble_spec(
    run: SimulationSession,
    user_id: int,
    scenario: Scenario,
    agent: Agent,
    resumption_handle: str | None,
    live_runtime_cfg: AgentRuntimeConfig,
) -> LiveSessionSpec:
    """Build an immutable ``LiveSessionSpec`` from validated ORM entities and Live LLM config."""
    personality_desc = agent.agent_personality.personality_description if agent.agent_personality else ""
    voice_name = _resolve_live_voice_name(agent.voice)
    initial_prompt = (scenario.initial_prompt or "").strip() or _DEFAULT_INITIAL_PROMPT
    system_prompt = build_one_on_one_system_prompt(
        OneOnOnePromptParams(
            scenario_name=scenario.name,
            scenario_overview=scenario.overview,
            scenario_instructions=scenario.system_instructions,
            agent_name=agent.name,
            agent_personality=personality_desc,
            agent_objective=agent.objective,
            agent_instructions=agent.instructions,
            agent_constraints=agent.constraints,
            agent_context=agent.context,
        )
    )
    scenario_id = scenario.id if scenario.id is not None else 0
    return LiveSessionSpec(
        run_id=run.id,
        user_id=user_id,
        research_subject_id=run.research_subject_id,
        scenario_id=scenario_id,
        scenario_name=scenario.name,
        agent_id=agent.id,
        agent_name=agent.name,
        system_prompt=system_prompt,
        voice_name=voice_name,
        initial_prompt=initial_prompt,
        resumption_handle=resumption_handle,
        model_name=live_runtime_cfg.model_name,
        thinking_level=live_runtime_cfg.thinking_level,
        whiteboard_enabled=bool(scenario.whiteboard_enabled),
        representation_rules=scenario.representation_rules or "",
    )


async def resolve_live_spec(
    db: DatabaseService,
    user_id: int,
    setup_msg: dict[str, Any],
) -> tuple[LiveSessionSpec | None, str | None]:
    """Validate scenario/agent ownership and assemble an immutable ``LiveSessionSpec``."""
    scenario_id = setup_msg.get("scenario_id")
    agent_id = setup_msg.get("agent_id")
    if not scenario_id or not agent_id:
        return None, "scenario_id and agent_id required"

    try:
        parsed_scenario_id = int(scenario_id)
    except (TypeError, ValueError):
        return None, "Invalid scenario_id"

    requested_run_id = setup_msg.get("run_id")
    async with db.unit_of_work() as uow:
        scenario = await uow.scenarios.get_scenario(parsed_scenario_id)
        agent = await uow.agents.get_agent(str(agent_id))
        if scenario is None or agent is None:
            return None, "Scenario or agent not found"
        if not _can_access_owned(scenario.owner_id, user_id):
            return None, "Access denied to this scenario"
        if agent.scenario_id != scenario.id or not _can_access_owned(agent.owner_id, user_id):
            return None, "Access denied to this agent"
        run, handle, run_err = await _resolve_or_create_run(
            uow,
            user_id=user_id,
            scenario=scenario,
            requested_run_id=str(requested_run_id) if requested_run_id else None,
        )
        if run is None:
            return None, run_err
        raw_configs = await uow.agent_llm_config.get_config_snapshot()
        live_runtime_cfg = resolve_agent_config(_map_agent_configs(raw_configs), AgentType.GEMINI_LIVE)
        return _assemble_spec(run, user_id, scenario, agent, handle, live_runtime_cfg), None


async def acquire_live_lease(
    websocket: WebSocket,
    db: DatabaseService,
    user_id: int,
    run_id: str,
) -> str | None:
    """Acquire a Postgres concurrency/rate-limit lease or close the socket with ``4029``."""
    limits = LiveLeaseLimits(
        max_concurrent=settings.GEMINI_LIVE_MAX_CONCURRENT_PER_USER,
        rate_limit_max=settings.GEMINI_LIVE_CONNECT_RATE_LIMIT_MAX,
        rate_limit_window_seconds=settings.GEMINI_LIVE_CONNECT_RATE_LIMIT_WINDOW_SECONDS,
        lease_ttl_seconds=settings.GEMINI_LIVE_LEASE_TTL_SECONDS,
    )
    async with db.unit_of_work() as uow:
        result = await uow.live_connections.acquire_lease(user_id=user_id, run_id=run_id, limits=limits)
    if result.status == LiveLeaseStatus.ACQUIRED and result.connection_id:
        return result.connection_id

    message = (
        "Too many connection attempts. Please wait before retrying."
        if result.status == LiveLeaseStatus.RATE_LIMITED
        else "Maximum concurrent live sessions reached for your account."
    )
    await websocket.send_json({"type": "error", "code": result.status.value, "message": message})
    await safe_close_ws(websocket, WS_CLOSE_RATE_LIMIT, message)
    return None


def _check_duration_limit(state: _LiveSessionState) -> str | None:
    """Return ``idle_timeout`` or ``max_duration`` when a cost guardrail fires."""
    now = time.monotonic()
    if now - state.started_at >= settings.GEMINI_LIVE_MAX_DURATION_SECONDS:
        return "max_duration"
    if now - state.last_activity_at >= settings.GEMINI_LIVE_IDLE_TIMEOUT_SECONDS:
        return "idle_timeout"
    return None


def _compute_guard_interval() -> float:
    """Return the sleep interval between lease renewals and duration guardrail checks."""
    return max(
        0.02,
        min(
            settings.GEMINI_LIVE_HEARTBEAT_INTERVAL_SECONDS,
            settings.GEMINI_LIVE_IDLE_TIMEOUT_SECONDS / 2,
            settings.GEMINI_LIVE_MAX_DURATION_SECONDS / 2,
        ),
    )


async def _cancel_tasks(tasks: set[asyncio.Task[None]]) -> None:
    """Cancel and drain a set of sibling asyncio tasks safely."""
    for task in tasks:
        if not task.done():
            task.cancel()
    for task in tasks:
        with contextlib.suppress(asyncio.CancelledError):
            await task


def _parse_teacher_whiteboard_msg(
    msg: dict[str, Any],
) -> tuple[TeacherBoardUpdate | None, bool, bytes | None, str]:
    """Parse an inbound ``whiteboard_update`` frame into a validated update bundle."""
    try:
        actions = [WhiteboardAction.model_validate(item) for item in (msg.get("board_diff") or [])]
        raw_strokes = msg.get("freehand_strokes")
        strokes = (
            simplify_freehand_strokes([FreehandStroke.model_validate(s).model_dump(mode="json") for s in raw_strokes])
            if raw_strokes is not None
            else None
        )
        base_version = int(msg.get("base_version", 0))
        snapshot_bytes, snapshot_mime = decode_whiteboard_snapshot(
            msg.get("snapshot_base64"),
            msg.get("snapshot_mime_type"),
        )
    except (ValidationError, SnapshotDecodeError, TypeError, ValueError):
        return None, False, None, "image/webp"

    freehand_changed = bool(msg.get("freehand_changed", False))
    focused_raw = msg.get("focused_element_id")
    focused_id = str(focused_raw) if focused_raw else None
    turn_id = f"live_t_{uuid.uuid4().hex[:12]}"
    update = TeacherBoardUpdate(
        turn_id=turn_id,
        base_version=base_version,
        board_diff=actions,
        freehand_strokes=strokes,
        focused_element_id=focused_id,
    )
    return update, freehand_changed, snapshot_bytes, snapshot_mime


class LiveSessionBridge:
    """Coordinates uplink, downlink, and lease guardrails under structured concurrency."""

    def __init__(
        self,
        *,
        websocket: WebSocket,
        deps: LiveSessionDeps,
    ) -> None:
        """Bind the bridge to an accepted WebSocket and injected runtime dependencies."""
        self._websocket = websocket
        self._db = deps.db
        self._orchestrator = deps.live_orchestrator
        self._artifact_service = deps.artifact_service
        self._spec = deps.spec
        self._connection_id = deps.connection_id
        self._queue = LiveRequestQueue()
        self._state = _LiveSessionState(resumption_handle=deps.spec.resumption_handle)

    async def _send_setup_complete(self) -> None:
        """Send ``setup_complete`` and enqueue ``initial_prompt`` for fresh (non-resumed) sessions."""
        payload: dict[str, Any] = {
            "type": "setup_complete",
            "run_id": self._spec.run_id,
            "whiteboard_enabled": self._spec.whiteboard_enabled,
        }
        is_resumed = bool(self._spec.resumption_handle)
        if not is_resumed:
            payload["initial_prompt"] = self._spec.initial_prompt
        await self._websocket.send_json(payload)
        if not is_resumed:
            self._queue.send_content(types.Content(role="user", parts=[types.Part(text=self._spec.initial_prompt)]))

    async def _handle_teacher_whiteboard_frame(self, msg: dict[str, Any]) -> None:
        """Commit teacher whiteboard updates atomically and forward narrated/visual context to Live."""
        if not self._spec.whiteboard_enabled:
            await self._websocket.send_json({"type": "error", "message": "Whiteboard is disabled for this scenario"})
            return
        update, freehand_changed, snapshot_bytes, snapshot_mime = _parse_teacher_whiteboard_msg(msg)
        if update is None:
            await self._websocket.send_json({"type": "error", "message": "Invalid whiteboard_update payload"})
            return

        artifact_key: str | None = None
        if snapshot_bytes and (freehand_changed or update.board_diff):
            artifact_key = await save_whiteboard_snapshot(
                self._artifact_service,
                user_id=self._spec.user_id,
                run_id=self._spec.run_id,
                turn_id=update.turn_id,
                image_bytes=snapshot_bytes,
                mime_type=snapshot_mime,
            )
        final_update = TeacherBoardUpdate(
            turn_id=update.turn_id,
            base_version=update.base_version,
            board_diff=update.board_diff,
            freehand_strokes=update.freehand_strokes,
            focused_element_id=update.focused_element_id,
            artifact_key=artifact_key,
        )
        outcome = await commit_board_turn_with_payload(
            self._db,
            self._spec.run_id,
            teacher_update=final_update,
        )
        if outcome.conflict and outcome.conflict_payload is not None:
            await self._websocket.send_json(
                {"type": "whiteboard_conflict", **outcome.conflict_payload.model_dump(mode="json")}
            )
            return
        if outcome.update_payload is None:
            return

        self._forward_teacher_board_to_live(
            _TeacherBoardLiveUpdate(
                board_version=outcome.board_version,
                narrated_board=outcome.update_payload.narrated_board,
                op_count=len(update.board_diff),
                freehand_changed=freehand_changed,
                snapshot_bytes=snapshot_bytes,
                snapshot_mime=snapshot_mime,
            )
        )
        await self._websocket.send_json(
            {
                "type": "whiteboard_update",
                "turn_id": update.turn_id,
                **outcome.update_payload.model_dump(mode="json"),
            }
        )

    def _forward_teacher_board_to_live(self, board_update: _TeacherBoardLiveUpdate) -> None:
        """Stream visual snapshot first, then silent (non-turn-completing) board narration to Live."""
        logger.info(
            "live_whiteboard_teacher_update",
            run_id=self._spec.run_id,
            board_version=board_update.board_version,
            op_count=board_update.op_count,
            freehand_changed=board_update.freehand_changed,
            has_snapshot=bool(board_update.snapshot_bytes),
            snapshot_mime=board_update.snapshot_mime if board_update.snapshot_bytes else None,
            snapshot_bytes=len(board_update.snapshot_bytes) if board_update.snapshot_bytes else 0,
        )
        if board_update.snapshot_bytes:
            self._queue.send_realtime(
                types.Blob(data=board_update.snapshot_bytes, mime_type=board_update.snapshot_mime)
            )
        self._queue.send_content(
            types.Content(
                role="user",
                parts=[types.Part(text=f"[Whiteboard Update] {board_update.narrated_board}")],
            ),
            partial=True,
        )

    async def _pump_downlink(self) -> None:
        """Forward binary PCM audio and JSON control frames from ADK Live to the WebSocket."""
        try:
            async for frame in self._orchestrator.open_live_stream(self._spec, self._queue):
                if frame.is_conversation_activity:
                    self._state.touch()
                if frame.resumption_handle:
                    self._state.resumption_handle = frame.resumption_handle
                if frame.audio_bytes is not None:
                    await self._websocket.send_bytes(frame.audio_bytes)
                if frame.json_payload is not None:
                    await self._websocket.send_json(frame.json_payload)
        except asyncio.CancelledError:
            raise
        except (WebSocketDisconnect, RuntimeError):
            return
        except (genai_errors.APIError, ConnectionClosed, OSError, ValueError, ValidationError) as exc:
            self._state.ended_reason = "stream_error"
            logger.warning("adk_live_relay_error", run_id=self._spec.run_id, error=str(exc))
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await self._websocket.send_json(
                    {"type": "error", "code": "live_stream_error", "message": "Live voice stream interrupted"}
                )

    async def _handle_text_control_frame(self, raw_text: str) -> bool:
        """Process one inbound JSON control frame; return ``False`` to terminate the session."""
        raw_len = len(raw_text.encode("utf-8"))
        if raw_len > settings.GEMINI_LIVE_MAX_WHITEBOARD_FRAME_BYTES:
            self._state.ended_reason = "frame_too_large"
            await safe_close_ws(self._websocket, WS_CLOSE_TOO_LARGE, "Frame too large")
            return False
        try:
            msg = json.loads(raw_text)
        except json.JSONDecodeError:
            logger.warning("gemini_live_ws_invalid_json", run_id=self._spec.run_id)
            return True
        if not isinstance(msg, dict):
            return True
        msg_type = msg.get("type")
        if msg_type != "whiteboard_update" and raw_len > settings.GEMINI_LIVE_MAX_WS_FRAME_BYTES:
            self._state.ended_reason = "frame_too_large"
            await safe_close_ws(self._websocket, WS_CLOSE_TOO_LARGE, "Frame too large")
            return False
        if msg_type == "end":
            return False
        if msg_type == "whiteboard_update":
            self._state.touch()
            await self._handle_teacher_whiteboard_frame(msg)
            return True
        if msg_type == "text":
            content = str(msg.get("content", "")).strip()
            if content:
                self._state.touch()
                self._queue.send_content(types.Content(role="user", parts=[types.Part(text=content)]))
            return True
        await self._websocket.send_json({"type": "error", "message": f"Unsupported message type: {msg_type}"})
        return True

    async def _handle_audio_frame(self, raw_bytes: bytes) -> bool:
        """Validate and forward one binary PCM uplink audio frame; return ``False`` to close."""
        if len(raw_bytes) > settings.GEMINI_LIVE_MAX_WS_FRAME_BYTES:
            self._state.ended_reason = "frame_too_large"
            await safe_close_ws(self._websocket, WS_CLOSE_TOO_LARGE, "Audio frame too large")
            return False
        if raw_bytes and not self._state.logged_first_uplink_audio:
            self._state.logged_first_uplink_audio = True
            logger.info(
                "gemini_live_uplink_audio_started",
                run_id=self._spec.run_id,
                chunk_bytes=len(raw_bytes),
            )
        self._queue.send_realtime(types.Blob(data=raw_bytes, mime_type=_PCM_INPUT_MIME_TYPE))
        return True

    async def _pump_uplink(self) -> None:
        """Pump binary PCM uplink audio and JSON control frames into ``LiveRequestQueue``."""
        try:
            while self._state.ended_reason is None:
                frame = await self._websocket.receive()
                if frame.get("type") == "websocket.disconnect":
                    return
                raw_bytes = frame.get("bytes")
                if raw_bytes is not None:
                    if not await self._handle_audio_frame(raw_bytes):
                        return
                    continue
                raw_text = frame.get("text")
                if isinstance(raw_text, str) and not await self._handle_text_control_frame(raw_text):
                    return
        except WebSocketDisconnect:
            logger.info("gemini_live_ws_disconnected", run_id=self._spec.run_id)

    async def _renew_lease_safely(self) -> None:
        """Extend the Postgres lease TTL, logging transient DB errors instead of aborting."""
        try:
            async with self._db.unit_of_work() as uow:
                await uow.live_connections.renew_lease(
                    self._connection_id,
                    ttl_seconds=settings.GEMINI_LIVE_LEASE_TTL_SECONDS,
                    resumption_handle=self._state.resumption_handle,
                )
        except SQLAlchemyError as exc:
            logger.warning("live_lease_renew_failed", run_id=self._spec.run_id, error=str(exc))

    async def _run_lease_guard(self) -> None:
        """Renew the Postgres lease and enforce idle-silence and max-duration caps."""
        interval = _compute_guard_interval()
        while True:
            await asyncio.sleep(interval)
            reason = _check_duration_limit(self._state)
            if reason is not None:
                self._state.ended_reason = reason
                with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                    await self._websocket.send_json({"type": "session_ended", "reason": reason})
                await safe_close_ws(self._websocket, WS_CLOSE_TIMEOUT, reason)
                return
            await self._renew_lease_safely()

    async def _release_lease(self) -> None:
        """Mark the Postgres lease disconnected and persist the latest resumption handle."""
        async with self._db.unit_of_work() as uow:
            await uow.live_connections.release_lease(
                self._connection_id,
                resumption_handle=self._state.resumption_handle,
            )

    async def run(self) -> None:
        """Execute uplink, downlink, and lease guardrails until any task finishes, then tear down."""
        downlink_task = asyncio.create_task(self._pump_downlink())
        guard_task = asyncio.create_task(self._run_lease_guard())
        uplink_task: asyncio.Task[None] | None = None
        try:
            await self._send_setup_complete()
            uplink_task = asyncio.create_task(self._pump_uplink())
            tasks: set[asyncio.Task[None]] = {uplink_task, downlink_task, guard_task}
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            self._queue.close()
            await _cancel_tasks(pending)
            for finished in done:
                exc = finished.exception()
                if exc is not None and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                    logger.warning("gemini_live_task_failed", run_id=self._spec.run_id, error=str(exc))
        except WebSocketDisconnect:
            logger.info("gemini_live_ws_disconnected", run_id=self._spec.run_id)
        finally:
            self._queue.close()
            remaining = {t for t in (uplink_task, downlink_task, guard_task) if t is not None}
            await _cancel_tasks(remaining)
            await self._release_lease()
            if self._state.ended_reason in (None, "stream_error"):
                await safe_close_ws(self._websocket, 1000, "Session ended")
