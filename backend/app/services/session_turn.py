"""SSE formatting, heartbeat framing, idempotent replay, and lazy streaming PCM TTS."""

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from google.adk.artifacts import BaseArtifactService

from app.core.domain import TurnRequest, TurnStreamEvent, WhiteboardContext
from app.core.logging import logger
from app.core.protocols import ClassroomOrchestrator, TextToSpeech
from app.core.whiteboard.artifacts import save_whiteboard_snapshot
from app.core.whiteboard.narrator import narrate_board
from app.core.whiteboard.schemas import WhiteboardAction
from app.models.simulation import TurnStatus
from app.schemas.simulation import SessionTurnRequest
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import (
    StudentBoardUpdate,
    TeacherBoardUpdate,
    TurnLeaseResult,
    TurnLeaseState,
)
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
    snapshot_bytes: bytes | None = None
    whiteboard_context: WhiteboardContext | None = None
    artifact_service: BaseArtifactService | None = None


@dataclass(slots=True)
class _ReplayCapture:
    """Buffers terminal turn payload fields for idempotent replay persistence."""

    utterance_transcribed: dict[str, Any] | None = None
    student_response: dict[str, Any] | None = None
    whiteboard_update: dict[str, Any] | None = None
    inline_feedback: list[str] | None = None
    audio_payload: dict[str, Any] | None = None
    warnings: list[dict[str, Any]] = field(default_factory=list)
    tts_ttfa_ms: float | None = None
    committed_board_version: int = 0

    def to_payload(self, board_version: int) -> dict[str, Any]:
        """Serialize captured fields into a JSON-safe replay dictionary."""
        payload: dict[str, Any] = {
            "board_version": board_version,
            "utterance_transcribed": self.utterance_transcribed,
            "student_response": self.student_response,
            "whiteboard_update": self.whiteboard_update,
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
    if payload.get("whiteboard_update") is not None:
        events.append(TurnStreamEvent(type="whiteboard_update", turn_id=turn_id, payload=payload["whiteboard_update"]))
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


def _has_teacher_board_delta(body: SessionTurnRequest) -> bool:
    """Return True when the teacher submitted any whiteboard mutation this turn."""
    return bool(
        body.board_diff or body.freehand_strokes is not None or body.focused_element_id or body.snapshot_base64
    )


def _spawn_artifact_upload(params: SessionTurnParams) -> asyncio.Task[str | None] | None:
    """Upload downscaled snapshot bytes concurrently when freehand or primitives changed."""
    should_upload = bool(
        params.snapshot_bytes
        and params.artifact_service is not None
        and (params.body.freehand_changed or params.body.board_diff)
    )
    if not should_upload or params.artifact_service is None or params.snapshot_bytes is None:
        return None
    return asyncio.create_task(
        save_whiteboard_snapshot(
            params.artifact_service,
            user_id=params.user_id,
            run_id=params.run_id,
            turn_id=params.body.turn_id,
            image_bytes=params.snapshot_bytes,
            mime_type=params.body.snapshot_mime_type,
        )
    )


async def _await_artifact_upload(
    upload_task: asyncio.Task[str | None] | None,
    *,
    turn_id: str,
    capture: _ReplayCapture,
    out_queue: asyncio.Queue[TurnStreamEvent | object],
) -> str | None:
    """Await optional snapshot upload, emitting a non-fatal warning on failure."""
    if upload_task is None:
        return None
    artifact_key = await upload_task
    if artifact_key is None:
        warn_payload = {
            "code": "artifact_upload_unavailable",
            "message": "Whiteboard snapshot could not be archived; continuing with narrated state.",
        }
        capture.warnings.append(warn_payload)
        await out_queue.put(TurnStreamEvent(type="warning", turn_id=turn_id, payload=warn_payload))
    return artifact_key


def _build_teacher_board_update(
    params: SessionTurnParams,
    artifact_key: str | None,
) -> TeacherBoardUpdate | None:
    """Build a ``TeacherBoardUpdate`` bundle when the teacher changed board state or ink."""
    if not _has_teacher_board_delta(params.body) and not artifact_key:
        return None
    base_ver = params.body.base_version if params.body.base_version is not None else params.board_version
    strokes = (
        [s.model_dump(mode="json") for s in params.body.freehand_strokes]
        if params.body.freehand_strokes is not None
        else None
    )
    return TeacherBoardUpdate(
        turn_id=params.body.turn_id,
        base_version=base_ver,
        board_diff=list(params.body.board_diff),
        freehand_strokes=strokes,
        focused_element_id=params.body.focused_element_id,
        artifact_key=artifact_key,
    )


async def _commit_whiteboard_post_llm(
    *,
    params: SessionTurnParams,
    database_service: DatabaseService,
    student_payload: dict[str, Any],
    upload_task: asyncio.Task[str | None] | None,
    capture: _ReplayCapture,
    out_queue: asyncio.Queue[TurnStreamEvent | object],
) -> None:
    """Await optional artifact upload and run short Tx 2 persisting teacher+student board ops."""
    raw_student_actions = student_payload.get("whiteboard_actions")
    has_student_meta = raw_student_actions is not None or bool(student_payload.get("fallback_triggered"))
    if not _has_teacher_board_delta(params.body) and not has_student_meta:
        return

    artifact_key = await _await_artifact_upload(
        upload_task,
        turn_id=params.body.turn_id,
        capture=capture,
        out_queue=out_queue,
    )
    teacher_update = _build_teacher_board_update(params, artifact_key)
    student_actions = [WhiteboardAction.model_validate(item) for item in (raw_student_actions or [])]
    student_update = StudentBoardUpdate(
        turn_id=params.body.turn_id,
        student_id=str(student_payload.get("student_id") or "student"),
        actions=student_actions,
        focused_element_id=student_payload.get("focused_element_id"),
        fallback_triggered=bool(student_payload.get("fallback_triggered", False)),
    )
    async with database_service.unit_of_work() as uow:
        commit_result = await uow.simulation_sessions.commit_board_turn(
            params.run_id,
            teacher_update=teacher_update,
            student_update=student_update,
        )

    state = commit_result.state
    capture.committed_board_version = state.board_version
    action_dicts = [a.model_dump(mode="json", exclude_none=True) for a in student_actions]
    update_payload: dict[str, Any] = {
        "board_version": state.board_version,
        "elements": list(state.elements or []),
        "freehand_strokes": list(state.freehand_strokes or []),
        "narrated_board": narrate_board(
            state.elements or [],
            current_turn_diff=action_dicts,
            focused_element_id=student_update.focused_element_id or params.body.focused_element_id,
            freehand_stroke_count=len(state.freehand_strokes or []),
        ),
        "student_actions": action_dicts,
        "focused_element_id": student_update.focused_element_id,
        "fallback_triggered": student_update.fallback_triggered,
        "snapshot_file": artifact_key,
        "conflict": commit_result.conflict,
    }
    capture.whiteboard_update = update_payload
    await out_queue.put(TurnStreamEvent(type="whiteboard_update", turn_id=params.body.turn_id, payload=update_payload))


async def _cancel_upload_task(upload_task: asyncio.Task[str | None] | None) -> None:
    """Cancel an in-flight artifact upload task safely."""
    if upload_task is not None and not upload_task.done():
        upload_task.cancel()
        await asyncio.gather(upload_task, return_exceptions=True)


@dataclass(slots=True)
class _RouteContext:
    """Shared per-turn routing dependencies passed to ``_route_orchestrator_event``."""

    params: SessionTurnParams
    database_service: DatabaseService
    tts: _StreamingTtsCoordinator
    capture: _ReplayCapture
    out_queue: asyncio.Queue[TurnStreamEvent | object]
    upload_task: asyncio.Task[str | None] | None


async def _route_orchestrator_event(event: TurnStreamEvent, ctx: _RouteContext) -> bool:
    """Handle a single orchestrator event and return True when the turn terminates."""
    if event.type == "guardrail_blocked":
        await _cancel_upload_task(ctx.upload_task)
        await _handle_blocked_turn(
            event,
            params=ctx.params,
            database_service=ctx.database_service,
            tts=ctx.tts,
            out_queue=ctx.out_queue,
        )
        return True
    if event.type == "utterance_transcribed":
        ctx.capture.utterance_transcribed = event.payload
    elif event.type == "student_text_delta":
        ctx.tts.feed(
            str(event.payload.get("delta", "")),
            student_id=event.payload.get("student_id"),
            voice_name=str(event.payload.get("voice_name", "")),
        )
    elif event.type == "student_response":
        ctx.capture.student_response = event.payload
        await ctx.out_queue.put(event)
        await _commit_whiteboard_post_llm(
            params=ctx.params,
            database_service=ctx.database_service,
            student_payload=event.payload,
            upload_task=ctx.upload_task,
            capture=ctx.capture,
            out_queue=ctx.out_queue,
        )
        ctx.tts.ensure_final_text(
            str(event.payload.get("text", "")),
            student_id=event.payload.get("student_id"),
            voice_name=str(event.payload.get("voice_name", "")),
        )
        return False
    elif event.type == "inline_feedback":
        ctx.capture.inline_feedback = list(event.payload.get("items", []))
    elif event.type == "warning":
        ctx.capture.warnings.append(event.payload)
    elif event.type == "done":
        await ctx.tts.finish(ctx.capture)
        final_version = ctx.capture.committed_board_version
        await _finalize_turn(
            ctx.database_service,
            ctx.params,
            TurnStatus.COMPLETED,
            ctx.capture.to_payload(final_version),
        )
        done_payload: dict[str, Any] = {**event.payload, "board_version": final_version}
        if ctx.tts.tts_ttfa_ms is not None:
            done_payload["tts_ttfa_ms"] = ctx.tts.tts_ttfa_ms
        await ctx.out_queue.put(TurnStreamEvent(type="done", turn_id=ctx.params.body.turn_id, payload=done_payload))
        return True
    await ctx.out_queue.put(event)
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
    capture = _ReplayCapture(committed_board_version=params.board_version)
    upload_task = _spawn_artifact_upload(params)
    ctx = _RouteContext(
        params=params,
        database_service=database_service,
        tts=tts,
        capture=capture,
        out_queue=out_queue,
        upload_task=upload_task,
    )
    turn_request = TurnRequest(
        run_id=params.run_id,
        user_id=params.user_id,
        scenario_id=params.scenario_id,
        turn_id=params.body.turn_id,
        teacher_text=params.body.teacher_text,
        teacher_audio=params.audio_bytes,
        teacher_audio_mime_type=params.body.audio_mime_type,
        target_agent_id=params.body.target_agent_id,
        whiteboard=params.whiteboard_context,
    )
    try:
        async for event in orchestrator.stream_turn(turn_request):
            if await _route_orchestrator_event(event, ctx):
                return
    except Exception as exc:  # noqa: BLE001
        await _cancel_upload_task(upload_task)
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
        await _cancel_upload_task(upload_task)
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
