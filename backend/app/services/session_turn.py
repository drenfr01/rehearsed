"""SSE formatting, heartbeat framing, idempotent replay, and non-fatal TTS orchestration."""

import asyncio
import base64
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.core.domain import TurnRequest, TurnStreamEvent, TurnStreamEventType
from app.core.logging import logger
from app.core.protocols import ClassroomOrchestrator, TextToSpeech
from app.models.simulation import TurnStatus
from app.schemas.simulation import SessionTurnRequest
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import TurnLeaseResult, TurnLeaseState

SSE_HEARTBEAT = ": keep-alive\n\n"
_TTS_VOICE_PROMPT = "Speak naturally as a curious middle school student in a classroom discussion."
_STREAM_END = object()


@dataclass(frozen=True, slots=True)
class SessionTurnParams:
    """Bundled inputs passed to ``execute_session_turn_events`` (satisfies PLR0913)."""

    run_id: str
    user_id: int
    scenario_id: int
    body: SessionTurnRequest
    board_version: int
    lease: TurnLeaseResult


@dataclass(slots=True)
class _ReplayCapture:
    """Buffers terminal turn payload fields for idempotent replay persistence."""

    student_response: dict[str, Any] | None = None
    inline_feedback: list[str] | None = None
    audio_payload: dict[str, Any] | None = None
    warnings: list[dict[str, Any]] = field(default_factory=list)

    def to_payload(self, board_version: int) -> dict[str, Any]:
        """Serialize captured fields into a JSON-safe replay dictionary."""
        return {
            "board_version": board_version,
            "student_response": self.student_response,
            "inline_feedback": self.inline_feedback,
            "audio": self.audio_payload,
            "warnings": self.warnings,
        }


def format_sse_event(event: TurnStreamEvent) -> str:
    """Serialize a typed ``TurnStreamEvent`` into SSE wire format."""
    # Place authoritative turn_id last so payload keys can never overwrite it.
    data = {**event.payload, "turn_id": event.turn_id}
    return f"event: {event.type.value}\ndata: {json.dumps(data)}\n\n"


async def stream_with_heartbeats(
    source: AsyncIterator[TurnStreamEvent],
    *,
    heartbeat_interval: float,
) -> AsyncIterator[str]:
    """Yield SSE-formatted chunks while injecting ``: keep-alive`` comments during pauses."""
    queue: asyncio.Queue[TurnStreamEvent | Exception | object] = asyncio.Queue()

    async def _produce() -> None:
        try:
            async for item in source:
                await queue.put(item)
        except Exception as exc:  # noqa: BLE001
            await queue.put(exc)
        finally:
            await queue.put(_STREAM_END)

    producer = asyncio.create_task(_produce())
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=heartbeat_interval)
            except TimeoutError:
                yield SSE_HEARTBEAT
                continue
            if item is _STREAM_END:
                return
            if isinstance(item, Exception):
                raise item
            if isinstance(item, TurnStreamEvent):
                yield format_sse_event(item)
    finally:
        if not producer.done():
            producer.cancel()
        await asyncio.gather(producer, return_exceptions=True)


async def _finalize_turn(
    database_service: DatabaseService,
    params: SessionTurnParams,
    status: TurnStatus,
    payload: dict[str, Any] | None = None,
) -> None:
    """Persist terminal turn status in a short, isolated Rehearsed transaction."""
    async with database_service.unit_of_work() as uow:
        await uow.simulation_sessions.finalize_turn_lease(
            params.run_id,
            params.body.turn_id,
            status=status,
            response_payload=payload,
            expected_lease_expires_at=params.lease.lease_expires_at,
        )


def _build_replay_events(params: SessionTurnParams) -> list[TurnStreamEvent]:
    """Construct cached SSE events for a previously completed ``turn_id``."""
    payload = params.lease.replay_payload or {}
    turn_id = params.body.turn_id
    board_version = int(payload.get("board_version", params.board_version))
    events: list[TurnStreamEvent] = []
    if payload.get("student_response") is not None:
        events.append(
            TurnStreamEvent(
                type=TurnStreamEventType.STUDENT_RESPONSE,
                turn_id=turn_id,
                payload=payload["student_response"],
            )
        )
    if params.body.include_audio and payload.get("audio") is not None:
        events.append(
            TurnStreamEvent(type=TurnStreamEventType.STUDENT_AUDIO, turn_id=turn_id, payload=payload["audio"])
        )
    if payload.get("inline_feedback") is not None:
        events.append(
            TurnStreamEvent(
                type=TurnStreamEventType.INLINE_FEEDBACK,
                turn_id=turn_id,
                payload={"items": payload["inline_feedback"]},
            )
        )
    for warning in payload.get("warnings") or []:
        events.append(TurnStreamEvent(type=TurnStreamEventType.WARNING, turn_id=turn_id, payload=warning))
    events.append(
        TurnStreamEvent(
            type=TurnStreamEventType.DONE,
            turn_id=turn_id,
            payload={"status": "completed", "replayed": True, "board_version": board_version},
        )
    )
    return events


async def _synthesize_audio_event(
    *,
    tts_service: TextToSpeech,
    turn_id: str,
    response_payload: dict[str, Any],
) -> TurnStreamEvent | None:
    """Synthesize student speech or degrade cleanly to a non-fatal ``warning`` event."""
    text = str(response_payload.get("text", "")).strip()
    voice_name = str(response_payload.get("voice_name", "")).strip()
    if not text or not voice_name:
        return None
    try:
        audio_bytes = await tts_service.synthesize(prompt=_TTS_VOICE_PROMPT, text=text, voice_name=voice_name)
    except Exception as exc:  # noqa: BLE001
        logger.warning("session_turn_tts_failed", turn_id=turn_id, error_type=type(exc).__name__, error=str(exc))
        return TurnStreamEvent(
            type=TurnStreamEventType.WARNING,
            turn_id=turn_id,
            payload={"code": "tts_unavailable", "message": "Student audio could not be generated."},
        )
    return TurnStreamEvent(
        type=TurnStreamEventType.STUDENT_AUDIO,
        turn_id=turn_id,
        payload={
            "student_id": response_payload.get("student_id"),
            "voice_name": voice_name,
            "mime_type": "audio/mpeg",
            "audio_base64": base64.b64encode(audio_bytes).decode("ascii"),
        },
    )


async def _handle_student_response_event(
    event: TurnStreamEvent,
    *,
    params: SessionTurnParams,
    tts_service: TextToSpeech,
    capture: _ReplayCapture,
) -> list[TurnStreamEvent]:
    """Emit ``student_response`` followed by optional TTS audio or degradation warning."""
    capture.student_response = event.payload
    emitted = [event]
    if not params.body.include_audio:
        return emitted
    audio_event = await _synthesize_audio_event(
        tts_service=tts_service,
        turn_id=params.body.turn_id,
        response_payload=event.payload,
    )
    if audio_event is None:
        return emitted
    if audio_event.type == TurnStreamEventType.STUDENT_AUDIO:
        capture.audio_payload = audio_event.payload
    else:
        capture.warnings.append(audio_event.payload)
    emitted.append(audio_event)
    return emitted


async def _handle_blocked_turn(
    event: TurnStreamEvent,
    *,
    params: SessionTurnParams,
    database_service: DatabaseService,
) -> list[TurnStreamEvent]:
    """Finalize a Model Armor blocked turn and emit ``guardrail_blocked`` + ``done``."""
    blocked_payload = {**event.payload, "board_version": params.board_version}
    await _finalize_turn(database_service, params, TurnStatus.BLOCKED)
    return [
        TurnStreamEvent(
            type=TurnStreamEventType.GUARDRAIL_BLOCKED, turn_id=params.body.turn_id, payload=blocked_payload
        ),
        TurnStreamEvent(
            type=TurnStreamEventType.DONE,
            turn_id=params.body.turn_id,
            payload={"status": "blocked", "board_version": params.board_version},
        ),
    ]


async def _dispatch_orchestrator_event(
    event: TurnStreamEvent,
    *,
    params: SessionTurnParams,
    tts_service: TextToSpeech,
    database_service: DatabaseService,
    capture: _ReplayCapture,
) -> tuple[list[TurnStreamEvent], bool]:
    """Map one orchestrator event to outbound SSE events and signal termination."""
    if event.type == TurnStreamEventType.GUARDRAIL_BLOCKED:
        return await _handle_blocked_turn(event, params=params, database_service=database_service), True
    if event.type == TurnStreamEventType.STUDENT_RESPONSE:
        out = await _handle_student_response_event(event, params=params, tts_service=tts_service, capture=capture)
        return out, False
    if event.type == TurnStreamEventType.INLINE_FEEDBACK:
        capture.inline_feedback = list(event.payload.get("items", []))
    elif event.type == TurnStreamEventType.WARNING:
        capture.warnings.append(event.payload)
    elif event.type == TurnStreamEventType.DONE:
        await _finalize_turn(
            database_service,
            params,
            TurnStatus.COMPLETED,
            capture.to_payload(params.board_version),
        )
        done_event = TurnStreamEvent(
            type=TurnStreamEventType.DONE,
            turn_id=params.body.turn_id,
            payload={**event.payload, "board_version": params.board_version},
        )
        return [done_event], True
    return [event], False


async def _safe_finalize_failed(database_service: DatabaseService, params: SessionTurnParams) -> None:
    """Release an unfinished turn lease as ``FAILED`` even under task cancellation."""
    try:
        await asyncio.shield(_finalize_turn(database_service, params, TurnStatus.FAILED))
    except Exception as cleanup_exc:  # noqa: BLE001
        logger.error(
            "session_turn_lease_cleanup_failed",
            run_id=params.run_id,
            turn_id=params.body.turn_id,
            error_type=type(cleanup_exc).__name__,
            error=str(cleanup_exc),
        )


def _error_events(params: SessionTurnParams) -> list[TurnStreamEvent]:
    """Build terminal ``error`` + ``done`` events for a failed turn."""
    return [
        TurnStreamEvent(
            type=TurnStreamEventType.ERROR,
            turn_id=params.body.turn_id,
            payload={"message": "Turn execution failed.", "board_version": params.board_version},
        ),
        TurnStreamEvent(
            type=TurnStreamEventType.DONE,
            turn_id=params.body.turn_id,
            payload={"status": "failed", "board_version": params.board_version},
        ),
    ]


async def _close_stream_if_supported(stream: AsyncIterator[TurnStreamEvent]) -> None:
    """Deterministically close async generators so trace contexts exit in the same task."""
    aclose = getattr(stream, "aclose", None)
    if callable(aclose):
        await aclose()


async def execute_session_turn_events(
    params: SessionTurnParams,
    *,
    orchestrator: ClassroomOrchestrator,
    tts_service: TextToSpeech,
    database_service: DatabaseService,
) -> AsyncIterator[TurnStreamEvent]:
    """Execute or replay one classroom turn without holding a DB session open across AI calls."""
    if params.lease.state == TurnLeaseState.REPLAY:
        for replay_event in _build_replay_events(params):
            yield replay_event
        return

    capture = _ReplayCapture()
    finalized = False
    turn_request = TurnRequest(
        run_id=params.run_id,
        user_id=params.user_id,
        scenario_id=params.scenario_id,
        turn_id=params.body.turn_id,
        teacher_text=params.body.teacher_text,
        target_agent_id=params.body.target_agent_id,
    )
    stream = orchestrator.stream_turn(turn_request)
    try:
        async for event in stream:
            out_events, is_terminal = await _dispatch_orchestrator_event(
                event,
                params=params,
                tts_service=tts_service,
                database_service=database_service,
                capture=capture,
            )
            if is_terminal:
                finalized = True
            for out_event in out_events:
                yield out_event
            if is_terminal:
                return
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "session_turn_failed",
            run_id=params.run_id,
            turn_id=params.body.turn_id,
            error_type=type(exc).__name__,
            error=str(exc),
            exc_info=True,
        )
        finalized = True
        await _finalize_turn(database_service, params, TurnStatus.FAILED)
        for err_event in _error_events(params):
            yield err_event
    finally:
        await _close_stream_if_supported(stream)
        if not finalized:
            await _safe_finalize_failed(database_service, params)
