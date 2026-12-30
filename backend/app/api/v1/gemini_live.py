"""WebSocket endpoint for 1-on-1 Gemini Live voice sessions backed by ADK."""

import asyncio
import contextlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from google.adk.agents import LiveRequestQueue
from google.genai import types
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.deps import can_access_owned_resource, get_database_service, get_live_orchestrator
from app.core.adk.live_orchestrator import ADKLiveOrchestrator, LiveSessionSpec
from app.core.adk.prompts import OneOnOnePromptParams, build_one_on_one_system_prompt
from app.core.config import Environment, compute_research_subject_id, settings
from app.core.logging import logger
from app.models.agent import AgentVoice, VoiceType
from app.models.simulation import OrchestratorBackend, SimulationMode, SimulationSession
from app.services.database.base import DatabaseService
from app.services.database.live_connection import LiveLeaseLimits, LiveLeaseStatus
from app.services.database.uow import UnitOfWork
from app.services.voice_design import is_custom_voice_id
from app.utils.auth import verify_token_any_type
from app.utils.sanitization import sanitize_string

router = APIRouter()

_WS_CLOSE_AUTH = 4001
_WS_CLOSE_ORIGIN = 4003
_WS_CLOSE_TIMEOUT = 4008
_WS_CLOSE_TOO_LARGE = 4009
_WS_CLOSE_RATE_LIMIT = 4029
_DEFAULT_VOICE = "Aoede"
_DEFAULT_INITIAL_PROMPT = "Hi, I'm the teacher. Please introduce yourself briefly."
_PCM_INPUT_MIME_TYPE = "audio/pcm;rate=16000"


@dataclass(slots=True)
class _LiveSessionState:
    """Mutable per-connection activity timestamps and latest resumption handle."""

    started_at: float = field(default_factory=time.monotonic)
    last_activity_at: float = field(default_factory=time.monotonic)
    resumption_handle: str | None = None
    ended_reason: str | None = None

    def touch(self) -> None:
        """Record activity from either the client or Gemini Live stream."""
        self.last_activity_at = time.monotonic()


def _is_allowed_ws_origin(websocket: WebSocket) -> bool:
    """Validate the WebSocket Origin header against ``ALLOWED_ORIGINS``."""
    origin = websocket.headers.get("origin")
    if not origin:
        return settings.ENVIRONMENT == Environment.TEST
    return origin in settings.ALLOWED_ORIGINS


async def _safe_close(websocket: WebSocket, code: int, reason: str) -> None:
    """Close a WebSocket quietly, ignoring already-closed transport errors."""
    with contextlib.suppress(RuntimeError, WebSocketDisconnect):
        await websocket.close(code=code, reason=reason)


async def _receive_setup_frame(websocket: WebSocket) -> dict[str, Any] | None:
    """Wait for a bounded, valid JSON ``setup`` frame within the pre-auth timeout."""
    try:
        frame = await asyncio.wait_for(
            websocket.receive(),
            timeout=settings.GEMINI_LIVE_PRE_AUTH_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        await _safe_close(websocket, _WS_CLOSE_AUTH, "Setup timeout")
        return None
    except WebSocketDisconnect:
        return None

    if frame.get("type") == "websocket.disconnect":
        return None
    text_data = frame.get("text")
    if not isinstance(text_data, str):
        await _safe_close(websocket, _WS_CLOSE_AUTH, "Expected setup JSON frame")
        return None
    if len(text_data.encode("utf-8")) > settings.GEMINI_LIVE_MAX_WS_FRAME_BYTES:
        await _safe_close(websocket, _WS_CLOSE_TOO_LARGE, "Frame too large")
        return None
    return await _parse_setup_json(websocket, text_data)


async def _parse_setup_json(websocket: WebSocket, text_data: str) -> dict[str, Any] | None:
    """Parse and validate that the initial frame is a JSON object with ``type='setup'``."""
    try:
        payload = json.loads(text_data)
    except json.JSONDecodeError:
        await _safe_close(websocket, _WS_CLOSE_AUTH, "Invalid setup JSON")
        return None
    if not isinstance(payload, dict) or payload.get("type") != "setup":
        await _safe_close(websocket, _WS_CLOSE_AUTH, "First frame must be setup")
        return None
    return payload


async def _resolve_user_id_from_token(
    subject: str,
    token_type: str,
    db: DatabaseService,
) -> int | None:
    """Resolve an authenticated, approved ``user_id`` from a verified token subject."""
    clean_subject = sanitize_string(subject)
    async with db.unit_of_work() as uow:
        if token_type == "session":  # noqa: S105
            session = await uow.sessions.get_session(clean_subject)
            if session is None:
                return None
            user = await uow.users.get_user(session.user_id)
        else:
            if not clean_subject.isdigit():
                return None
            user = await uow.users.get_user(int(clean_subject))
        if user is None or not user.is_approved:
            return None
        return user.id


async def _authenticate_setup_token(
    websocket: WebSocket,
    raw_token: Any,
    db: DatabaseService,
) -> int | None:
    """Verify the JWT supplied inside the ``setup`` frame and return its ``user_id``."""
    if not isinstance(raw_token, str) or not raw_token.strip():
        await _safe_close(websocket, _WS_CLOSE_AUTH, "Missing token")
        return None
    try:
        verified = verify_token_any_type(sanitize_string(raw_token))
        if verified is None:
            await _safe_close(websocket, _WS_CLOSE_AUTH, "Invalid token")
            return None
        user_id = await _resolve_user_id_from_token(verified[0], verified[1], db)
        if user_id is None:
            await _safe_close(websocket, _WS_CLOSE_AUTH, "Session not found")
            return None
        return user_id
    except (SQLAlchemyError, ValueError) as exc:
        logger.error("ws_auth_failed", error=str(exc))
        await _safe_close(websocket, _WS_CLOSE_AUTH, "Authentication failed")
        return None


async def _build_scenario_snapshot(uow: UnitOfWork, scenario: Any, agent: Any) -> dict[str, Any]:
    """Capture minimal frozen metadata when auto-creating a 1-on-1 ``SimulationSession``."""
    llm_snapshot = await uow.agent_llm_config.get_config_snapshot()
    return {
        "scenario": {
            "id": scenario.id,
            "name": scenario.name,
            "overview": scenario.overview,
            "system_instructions": scenario.system_instructions,
            "initial_prompt": scenario.initial_prompt,
        },
        "agents": [{"id": agent.id, "name": agent.name}],
        "resolved_llm_config": llm_snapshot,
    }


async def _resolve_or_create_run(
    uow: UnitOfWork,
    *,
    user_id: int,
    scenario: Any,
    agent: Any,
    requested_run_id: str | None,
) -> tuple[SimulationSession | None, str | None, str | None]:
    """Load an existing owned run or create a new 1-on-1 ADK ``SimulationSession``."""
    if requested_run_id:
        run = await uow.simulation_sessions.get_run(requested_run_id)
        if run is None or run.user_id != user_id or run.scenario_id != scenario.id:
            return None, None, "Simulation session not found or access denied"
        handle = await uow.live_connections.get_latest_resumption_handle(run.id)
        return run, handle, None

    snapshot = await _build_scenario_snapshot(uow, scenario, agent)
    llm_config = snapshot.pop("resolved_llm_config")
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
    return created, None, None


async def _resolve_live_spec(
    db: DatabaseService,
    user_id: int,
    setup_msg: dict[str, Any],
) -> tuple[LiveSessionSpec | None, str | None]:
    """Validate scenario/agent ownership and assemble an immutable ``LiveSessionSpec``."""
    scenario_id = setup_msg.get("scenario_id")
    agent_id = setup_msg.get("agent_id")
    if not scenario_id or not agent_id:
        return None, "scenario_id and agent_id required"

    requested_run_id = setup_msg.get("run_id")
    try:
        parsed_scenario_id = int(scenario_id)
    except (TypeError, ValueError):
        return None, "Invalid scenario_id"
    async with db.unit_of_work() as uow:
        scenario = await uow.scenarios.get_scenario(parsed_scenario_id)
        agent = await uow.agents.get_agent(str(agent_id))
        if scenario is None or agent is None:
            return None, "Scenario or agent not found"
        if scenario.owner_id is not None and scenario.owner_id != user_id:
            return None, "Access denied to this scenario"
        if agent.scenario_id != scenario.id or not can_access_owned_resource(agent.owner_id, user_id):
            return None, "Access denied to this agent"
        run, handle, run_err = await _resolve_or_create_run(
            uow,
            user_id=user_id,
            scenario=scenario,
            agent=agent,
            requested_run_id=str(requested_run_id) if requested_run_id else None,
        )
        if run is None:
            return None, run_err
        return _assemble_spec(run, user_id, scenario, agent, handle), None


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
    scenario: Any,
    agent: Any,
    resumption_handle: str | None,
) -> LiveSessionSpec:
    """Build a ``LiveSessionSpec`` from validated ORM entities."""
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
    return LiveSessionSpec(
        run_id=run.id,
        user_id=user_id,
        research_subject_id=run.research_subject_id,
        scenario_id=scenario.id,
        scenario_name=scenario.name,
        agent_id=agent.id,
        agent_name=agent.name,
        system_prompt=system_prompt,
        voice_name=voice_name,
        initial_prompt=initial_prompt,
        resumption_handle=resumption_handle,
    )


async def _acquire_live_lease(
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
    await _safe_close(websocket, _WS_CLOSE_RATE_LIMIT, message)
    return None


async def _relay_adk_to_ws(
    websocket: WebSocket,
    live_orchestrator: ADKLiveOrchestrator,
    spec: LiveSessionSpec,
    queue: LiveRequestQueue,
    state: _LiveSessionState,
) -> None:
    """Forward binary PCM audio and JSON control frames from ADK Live to the WebSocket."""
    try:
        async for frame in live_orchestrator.open_live_stream(spec, queue):
            state.touch()
            if frame.resumption_handle:
                state.resumption_handle = frame.resumption_handle
            if frame.audio_bytes is not None:
                await websocket.send_bytes(frame.audio_bytes)
            if frame.json_payload is not None:
                await websocket.send_json(frame.json_payload)
    except asyncio.CancelledError:
        raise
    except (WebSocketDisconnect, RuntimeError):
        return
    except (OSError, ValueError, ValidationError) as exc:
        logger.warning("adk_live_relay_error", run_id=spec.run_id, error=str(exc))
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await websocket.send_json({"type": "error", "message": "Live voice stream interrupted"})


def _check_duration_limit(state: _LiveSessionState) -> str | None:
    """Return ``idle_timeout`` or ``max_duration`` when a cost guardrail fires."""
    now = time.monotonic()
    if now - state.started_at >= settings.GEMINI_LIVE_MAX_DURATION_SECONDS:
        return "max_duration"
    if now - state.last_activity_at >= settings.GEMINI_LIVE_IDLE_TIMEOUT_SECONDS:
        return "idle_timeout"
    return None


async def _heartbeat_and_limits_loop(
    websocket: WebSocket,
    db: DatabaseService,
    connection_id: str,
    state: _LiveSessionState,
) -> None:
    """Renew the Postgres lease and enforce idle-silence and max-duration caps."""
    interval = max(
        0.02,
        min(
            settings.GEMINI_LIVE_HEARTBEAT_INTERVAL_SECONDS,
            settings.GEMINI_LIVE_IDLE_TIMEOUT_SECONDS / 2,
            settings.GEMINI_LIVE_MAX_DURATION_SECONDS / 2,
        ),
    )
    while True:
        await asyncio.sleep(interval)
        reason = _check_duration_limit(state)
        if reason is not None:
            state.ended_reason = reason
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await websocket.send_json({"type": "session_ended", "reason": reason})
            await _safe_close(websocket, _WS_CLOSE_TIMEOUT, reason)
            return
        async with db.unit_of_work() as uow:
            await uow.live_connections.renew_lease(
                connection_id,
                ttl_seconds=settings.GEMINI_LIVE_LEASE_TTL_SECONDS,
                resumption_handle=state.resumption_handle,
            )


async def _handle_text_control_frame(
    websocket: WebSocket,
    raw_text: str,
    queue: LiveRequestQueue,
    state: _LiveSessionState,
) -> bool:
    """Process one inbound JSON control frame; return ``False`` to end the session."""
    if len(raw_text.encode("utf-8")) > settings.GEMINI_LIVE_MAX_WS_FRAME_BYTES:
        await _safe_close(websocket, _WS_CLOSE_TOO_LARGE, "Frame too large")
        return False
    try:
        msg = json.loads(raw_text)
    except json.JSONDecodeError:
        logger.warning("gemini_live_ws_invalid_json")
        return True
    if not isinstance(msg, dict):
        return True
    msg_type = msg.get("type")
    if msg_type == "end":
        return False
    if msg_type == "text":
        content = str(msg.get("content", "")).strip()
        if content:
            state.touch()
            queue.send_content(types.Content(role="user", parts=[types.Part(text=content)]))
        return True
    await websocket.send_json({"type": "error", "message": f"Unsupported message type: {msg_type}"})
    return True


async def _receive_client_frames(
    websocket: WebSocket,
    queue: LiveRequestQueue,
    state: _LiveSessionState,
) -> None:
    """Pump binary PCM uplink audio and JSON control frames into ``LiveRequestQueue``."""
    while state.ended_reason is None:
        frame = await websocket.receive()
        if frame.get("type") == "websocket.disconnect":
            return
        raw_bytes = frame.get("bytes")
        if raw_bytes is not None:
            if len(raw_bytes) > settings.GEMINI_LIVE_MAX_WS_FRAME_BYTES:
                await _safe_close(websocket, _WS_CLOSE_TOO_LARGE, "Audio frame too large")
                return
            state.touch()
            queue.send_realtime(types.Blob(data=raw_bytes, mime_type=_PCM_INPUT_MIME_TYPE))
            continue
        raw_text = frame.get("text")
        if isinstance(raw_text, str):
            should_continue = await _handle_text_control_frame(websocket, raw_text, queue, state)
            if not should_continue:
                return


async def _cancel_task(task: asyncio.Task[None]) -> None:
    """Cancel and await a background asyncio task safely."""
    if not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _run_live_session(
    websocket: WebSocket,
    db: DatabaseService,
    live_orchestrator: ADKLiveOrchestrator,
    spec: LiveSessionSpec,
    connection_id: str,
) -> None:
    """Run the bidirectional Live loop and release the Postgres lease on teardown."""
    queue = LiveRequestQueue()
    state = _LiveSessionState(resumption_handle=spec.resumption_handle)
    relay_task = asyncio.create_task(_relay_adk_to_ws(websocket, live_orchestrator, spec, queue, state))
    heartbeat_task = asyncio.create_task(_heartbeat_and_limits_loop(websocket, db, connection_id, state))
    try:
        await websocket.send_json(
            {"type": "setup_complete", "run_id": spec.run_id, "initial_prompt": spec.initial_prompt}
        )
        queue.send_content(types.Content(role="user", parts=[types.Part(text=spec.initial_prompt)]))
        await _receive_client_frames(websocket, queue, state)
    except WebSocketDisconnect:
        logger.info("gemini_live_ws_disconnected", run_id=spec.run_id)
    finally:
        queue.close()
        await _cancel_task(heartbeat_task)
        await _cancel_task(relay_task)
        async with db.unit_of_work() as uow:
            await uow.live_connections.release_lease(connection_id, resumption_handle=state.resumption_handle)
        if state.ended_reason is None:
            await _safe_close(websocket, 1000, "Session ended")


@router.websocket("/ws")
async def gemini_live_ws(
    websocket: WebSocket,
    db: DatabaseService = Depends(get_database_service),
    live_orchestrator: ADKLiveOrchestrator = Depends(get_live_orchestrator),
) -> None:
    """WebSocket endpoint for 1-on-1 Gemini Live voice sessions via ADK ``Runner.run_live``.

    Protocol:
      Client -> Server:
        JSON setup frame (within 5s):
          { "type": "setup", "token": "<jwt>", "scenario_id": int, "agent_id": str, "run_id"?: str }
        Binary frames: raw PCM 16-bit 16kHz uplink audio (20-40ms chunks)
        JSON control frames:
          { "type": "text", "content": "..." }
          { "type": "end" }

      Server -> Client:
        Binary frames: raw PCM 16-bit 24kHz downlink audio
        JSON frames:
          { "type": "setup_complete", "run_id": str, "initial_prompt": str }
          { "type": "transcript_user", "text": str }
          { "type": "transcript_agent", "text": str }
          { "type": "interrupted" }
          { "type": "turn_complete" }
          { "type": "resumption_update", "resumable": bool }
          { "type": "go_away", "time_left": str }
          { "type": "session_ended", "reason": "idle_timeout" | "max_duration" }
          { "type": "error", "message": str, "code"?: str }
    """
    if not _is_allowed_ws_origin(websocket):
        logger.warning("ws_origin_rejected", origin=websocket.headers.get("origin"))
        await _safe_close(websocket, _WS_CLOSE_ORIGIN, "Origin not allowed")
        return

    await websocket.accept()
    setup_msg = await _receive_setup_frame(websocket)
    if setup_msg is None:
        return
    user_id = await _authenticate_setup_token(websocket, setup_msg.get("token"), db)
    if user_id is None:
        return
    spec, spec_err = await _resolve_live_spec(db, user_id, setup_msg)
    if spec is None:
        await websocket.send_json({"type": "error", "message": spec_err or "Invalid setup"})
        await _safe_close(websocket, _WS_CLOSE_AUTH, spec_err or "Invalid setup")
        return
    connection_id = await _acquire_live_lease(websocket, db, user_id, spec.run_id)
    if connection_id is None:
        return

    logger.info("gemini_live_ws_connected", run_id=spec.run_id, user_id=user_id)
    await _run_live_session(websocket, db, live_orchestrator, spec, connection_id)
