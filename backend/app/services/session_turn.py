"""SSE formatting, heartbeat framing, idempotent replay, and lazy streaming PCM TTS."""

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.core.domain import TurnRequest, TurnStreamEvent
from app.core.logging import logger
from app.core.protocols import ClassroomOrchestrator, TextToSpeech
from app.models.simulation import TurnStatus
from app.schemas.simulation import SessionTurnRequest
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import TurnLeaseResult, TurnLeaseState
from app.services.gemini_text_to_speech import PCM_SAMPLE_RATE_HZ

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
    audio_bytes: bytes | None = None


@dataclass(slots=True)
class _ReplayCapture:
    """Buffers terminal turn payload fields for idempotent replay persistence."""

    utterance_transcribed: dict[str, Any] | None = None
    student_response: dict[str, Any] | None = None
    inline_feedback: list[str] | None = None
    audio_payload: dict[str, Any] | None = None
    warnings: list[dict[str, Any]] = field(default_factory=list)
    tts_ttfa_ms: float | None = None

    def to_payload(self, board_version: int) -> dict[str, Any]:
        """Serialize captured fields into a JSON-safe replay dictionary."""
        payload: dict[str, Any] = {
            "board_version": board_version,
            "utterance_transcribed": self.utterance_transcribed,
            "student_response": self.student_response,
            "inline_feedback": self.inline_feedback,
            "audio": self.audio_payload,
            "warnings": self.warnings,
        }
        if self.tts_ttfa_ms is not None:
            payload["tts_ttfa_ms"] = self.tts_ttfa_ms
        return payload


def format_sse_event(event: TurnStreamEvent) -> str:
    """Serialize a typed ``TurnStreamEvent`` into SSE wire format."""
    data = {"turn_id": event.turn_id, **event.payload}
    return f"event: {event.type}\ndata: {json.dumps(data)}\n\n"


async def stream_with_heartbeats(
    source: AsyncIterator[TurnStreamEvent],
    *,
    heartbeat_interval: float,
) -> AsyncIterator[str]:
    """Yield SSE-formatted chunks while injecting ``: keep-alive`` comments during pauses."""
    queue: asyncio.Queue[TurnStreamEvent | BaseException | object] = asyncio.Queue()

    async def _produce() -> None:
        try:
            async for item in source:
                await queue.put(item)
        except BaseException as exc:  # noqa: BLE001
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
            if isinstance(item, BaseException):
                raise item
            assert isinstance(item, TurnStreamEvent)  # noqa: S101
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
        )


def _build_replay_events(params: SessionTurnParams) -> list[TurnStreamEvent]:
    """Construct the ordered replay event list for a completed ``turn_id``."""
    payload = params.lease.replay_payload or {}
    turn_id = params.body.turn_id
    board_version = int(payload.get("board_version", params.board_version))
    events: list[TurnStreamEvent] = []
    if payload.get("utterance_transcribed") is not None:
        events.append(
            TurnStreamEvent(
                type="utterance_transcribed",
                turn_id=turn_id,
                payload=payload["utterance_transcribed"],
            )
        )
    if payload.get("student_response") is not None:
        events.append(TurnStreamEvent(type="student_response", turn_id=turn_id, payload=payload["student_response"]))
    audio = payload.get("audio")
    if audio is not None:
        event_type = "student_audio_chunk" if audio.get("mime_type") == "audio/pcm" else "student_audio"
        audio_payload = {"chunk_index": 0, **audio} if event_type == "student_audio_chunk" else audio
        events.append(TurnStreamEvent(type=event_type, turn_id=turn_id, payload=audio_payload))
    if payload.get("inline_feedback") is not None:
        events.append(
            TurnStreamEvent(
                type="inline_feedback",
                turn_id=turn_id,
                payload={"items": payload["inline_feedback"]},
            )
        )
    done_payload: dict[str, Any] = {
        "status": "completed",
        "replayed": True,
        "board_version": board_version,
    }
    if payload.get("tts_ttfa_ms") is not None:
        done_payload["tts_ttfa_ms"] = payload["tts_ttfa_ms"]
    events.append(TurnStreamEvent(type="done", turn_id=turn_id, payload=done_payload))
    return events


def _iter_replay_events(params: SessionTurnParams) -> AsyncIterator[TurnStreamEvent]:
    """Return an async iterator emitting cached events for a completed ``turn_id``."""

    async def _gen() -> AsyncIterator[TurnStreamEvent]:
        for replay_event in _build_replay_events(params):
            yield replay_event

    return _gen()


class _StreamingTtsCoordinator:
    """Lazily pipelines text deltas through ``TextToSpeech.synthesize_stream`` into SSE chunks."""

    def __init__(
        self,
        *,
        tts_service: TextToSpeech,
        turn_id: str,
        enabled: bool,
        turn_start: float,
        out_queue: asyncio.Queue[TurnStreamEvent | object],
    ) -> None:
        self._tts = tts_service
        self._turn_id = turn_id
        self._enabled = enabled
        self._turn_start = turn_start
        self._out_queue = out_queue
        self._text_queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._student_id: str | None = None
        self._voice_name = ""
        self._pcm_buffer = bytearray()
        self._chunk_index = 0
        self.tts_ttfa_ms: float | None = None

    def feed(self, text: str, *, student_id: str | None, voice_name: str) -> None:
        """Queue a text chunk and start ``synthesize_stream`` lazily on first voice-bearing delta."""
        if not self._enabled or self._closed or not text:
            return
        if voice_name and not self._voice_name:
            self._voice_name = voice_name
        if student_id and not self._student_id:
            self._student_id = student_id
        if self._task is None and self._voice_name:
            self._task = asyncio.create_task(self._run_synthesis())
        if self._task is not None:
            self._text_queue.put_nowait(text)

    def ensure_final_text(self, text: str, *, student_id: str | None, voice_name: str) -> None:
        """Trigger synthesis for non-delta turns (e.g., whiteboard mode) if not started yet."""
        if self._task is None and text.strip():
            self.feed(text, student_id=student_id, voice_name=voice_name)

    async def finish(self, capture: _ReplayCapture) -> None:
        """Signal end-of-text, await streaming audio completion, and record replay payload."""
        if not self._closed:
            self._closed = True
            self._text_queue.put_nowait(None)
        if self._task is not None:
            await self._task
        if self._pcm_buffer:
            capture.audio_payload = {
                "student_id": self._student_id,
                "voice_name": self._voice_name,
                "mime_type": "audio/pcm",
                "sample_rate": PCM_SAMPLE_RATE_HZ,
                "audio_base64": base64.b64encode(bytes(self._pcm_buffer)).decode("ascii"),
            }
            capture.tts_ttfa_ms = self.tts_ttfa_ms

    async def abort(self) -> None:
        """Cancel any active TTS task immediately (e.g., blocked or failed turns)."""
        self._closed = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _iter_text(self) -> AsyncIterator[str]:
        while True:
            item = await self._text_queue.get()
            if item is None:
                return
            yield item

    async def _run_synthesis(self) -> None:
        try:
            async for pcm_chunk in self._tts.synthesize_stream(
                prompt=_TTS_VOICE_PROMPT,
                text_stream=self._iter_text(),
                voice_name=self._voice_name,
            ):
                if not pcm_chunk:
                    continue
                if self.tts_ttfa_ms is None:
                    self.tts_ttfa_ms = round((time.perf_counter() - self._turn_start) * 1000.0, 2)
                self._pcm_buffer.extend(pcm_chunk)
                event = TurnStreamEvent(
                    type="student_audio_chunk",
                    turn_id=self._turn_id,
                    payload={
                        "chunk_index": self._chunk_index,
                        "student_id": self._student_id,
                        "voice_name": self._voice_name,
                        "mime_type": "audio/pcm",
                        "sample_rate": PCM_SAMPLE_RATE_HZ,
                        "audio_base64": base64.b64encode(pcm_chunk).decode("ascii"),
                    },
                )
                self._chunk_index += 1
                await self._out_queue.put(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "session_turn_tts_failed",
                turn_id=self._turn_id,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            await self._out_queue.put(
                TurnStreamEvent(
                    type="warning",
                    turn_id=self._turn_id,
                    payload={"code": "tts_unavailable", "message": "Student audio could not be generated."},
                )
            )


async def _handle_blocked_turn(
    event: TurnStreamEvent,
    *,
    params: SessionTurnParams,
    database_service: DatabaseService,
    tts: _StreamingTtsCoordinator,
    out_queue: asyncio.Queue[TurnStreamEvent | object],
) -> None:
    """Abort TTS, finalize blocked turn status, and emit ``guardrail_blocked`` + ``done``."""
    await tts.abort()
    await _finalize_turn(database_service, params, TurnStatus.BLOCKED)
    await out_queue.put(
        TurnStreamEvent(
            type="guardrail_blocked",
            turn_id=params.body.turn_id,
            payload={**event.payload, "board_version": params.board_version},
        )
    )
    await out_queue.put(
        TurnStreamEvent(
            type="done",
            turn_id=params.body.turn_id,
            payload={"status": "blocked", "board_version": params.board_version},
        )
    )


async def _route_orchestrator_event(
    event: TurnStreamEvent,
    *,
    params: SessionTurnParams,
    database_service: DatabaseService,
    tts: _StreamingTtsCoordinator,
    capture: _ReplayCapture,
    out_queue: asyncio.Queue[TurnStreamEvent | object],
) -> bool:
    """Handle a single orchestrator event and return True when the turn terminates."""
    if event.type == "guardrail_blocked":
        await _handle_blocked_turn(
            event,
            params=params,
            database_service=database_service,
            tts=tts,
            out_queue=out_queue,
        )
        return True
    if event.type == "utterance_transcribed":
        capture.utterance_transcribed = event.payload
    elif event.type == "student_text_delta":
        tts.feed(
            str(event.payload.get("delta", "")),
            student_id=event.payload.get("student_id"),
            voice_name=str(event.payload.get("voice_name", "")),
        )
    elif event.type == "student_response":
        capture.student_response = event.payload
        tts.ensure_final_text(
            str(event.payload.get("text", "")),
            student_id=event.payload.get("student_id"),
            voice_name=str(event.payload.get("voice_name", "")),
        )
    elif event.type == "inline_feedback":
        capture.inline_feedback = list(event.payload.get("items", []))
    elif event.type == "warning":
        capture.warnings.append(event.payload)
    elif event.type == "done":
        await tts.finish(capture)
        await _finalize_turn(
            database_service,
            params,
            TurnStatus.COMPLETED,
            capture.to_payload(params.board_version),
        )
        done_payload: dict[str, Any] = {**event.payload, "board_version": params.board_version}
        if tts.tts_ttfa_ms is not None:
            done_payload["tts_ttfa_ms"] = tts.tts_ttfa_ms
        await out_queue.put(TurnStreamEvent(type="done", turn_id=params.body.turn_id, payload=done_payload))
        return True
    await out_queue.put(event)
    return False


async def _produce_orchestrator_events(
    params: SessionTurnParams,
    *,
    orchestrator: ClassroomOrchestrator,
    database_service: DatabaseService,
    tts: _StreamingTtsCoordinator,
    out_queue: asyncio.Queue[TurnStreamEvent | object],
) -> None:
    """Run the orchestrator, pipeline text deltas into TTS, and publish SSE events."""
    capture = _ReplayCapture()
    turn_request = TurnRequest(
        run_id=params.run_id,
        user_id=params.user_id,
        scenario_id=params.scenario_id,
        turn_id=params.body.turn_id,
        teacher_text=params.body.teacher_text,
        teacher_audio=params.audio_bytes,
        teacher_audio_mime_type=params.body.audio_mime_type,
        target_agent_id=params.body.target_agent_id,
    )
    try:
        async for event in orchestrator.stream_turn(turn_request):
            done = await _route_orchestrator_event(
                event,
                params=params,
                database_service=database_service,
                tts=tts,
                capture=capture,
                out_queue=out_queue,
            )
            if done:
                return
    except Exception as exc:  # noqa: BLE001
        await tts.abort()
        logger.error("session_turn_failed", run_id=params.run_id, turn_id=params.body.turn_id, error=str(exc))
        await _finalize_turn(database_service, params, TurnStatus.FAILED)
        await out_queue.put(
            TurnStreamEvent(
                type="error",
                turn_id=params.body.turn_id,
                payload={"message": "Turn execution failed.", "board_version": params.board_version},
            )
        )
        await out_queue.put(
            TurnStreamEvent(
                type="done",
                turn_id=params.body.turn_id,
                payload={"status": "failed", "board_version": params.board_version},
            )
        )
    finally:
        await tts.abort()
        await out_queue.put(_STREAM_END)


async def execute_session_turn_events(
    params: SessionTurnParams,
    *,
    orchestrator: ClassroomOrchestrator,
    tts_service: TextToSpeech,
    database_service: DatabaseService,
) -> AsyncIterator[TurnStreamEvent]:
    """Execute or replay one classroom turn with concurrent clause-buffered PCM TTS."""
    if params.lease.state == TurnLeaseState.REPLAY:
        async for replay_event in _iter_replay_events(params):
            yield replay_event
        return

    out_queue: asyncio.Queue[TurnStreamEvent | object] = asyncio.Queue()
    tts = _StreamingTtsCoordinator(
        tts_service=tts_service,
        turn_id=params.body.turn_id,
        enabled=params.body.include_audio,
        turn_start=time.perf_counter(),
        out_queue=out_queue,
    )
    producer = asyncio.create_task(
        _produce_orchestrator_events(
            params,
            orchestrator=orchestrator,
            database_service=database_service,
            tts=tts,
            out_queue=out_queue,
        )
    )
    try:
        while True:
            item = await out_queue.get()
            if item is _STREAM_END:
                return
            assert isinstance(item, TurnStreamEvent)  # noqa: S101
            yield item
    finally:
        if not producer.done():
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
        await tts.abort()
