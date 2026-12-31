"""SSE formatting, heartbeat framing, idempotent replay, and lazy streaming PCM TTS."""

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from google.adk.artifacts import BaseArtifactService

from app.core.domain import TurnRequest, TurnStreamEvent, TurnStreamEventType, WhiteboardContext
from app.core.logging import logger
from app.core.protocols import ClassroomOrchestrator, TextToSpeech
from app.core.whiteboard.artifacts import save_whiteboard_snapshot
from app.core.whiteboard.schemas import WhiteboardAction
from app.core.whiteboard.sketch_compiler import WhiteboardSketchCompiler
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
from app.services.voice_design import is_custom_voice_id
from app.services.whiteboard_service import (
    SketchResolutionOptions,
    WhiteboardCommitOutcome,
    commit_board_turn_with_payload,
    resolve_sketch_actions,
)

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
    tts_model_name: str | None = None
    sketch_compiler: WhiteboardSketchCompiler | None = None
    representation_rules: str = ""


@dataclass(frozen=True, slots=True)
class _TtsCoordinatorOptions:
    """Per-turn options for ``_StreamingTtsCoordinator`` (satisfies PLR0913)."""

    turn_id: str
    turn_start: float
    enabled: bool
    model_name: str | None = None


@dataclass(slots=True)
class _ReplayCapture:
    """Buffers terminal turn payload fields for idempotent replay persistence.

    Raw uncompressed PCM chunks are intentionally excluded from Postgres JSONB
    to prevent ~1 MB per-turn row bloat; metadata and warnings are preserved.
    """

    student_response: dict[str, Any] | None = None
    whiteboard_update: dict[str, Any] | None = None
    inline_feedback: list[str] | None = None
    warnings: list[dict[str, Any]] = field(default_factory=list)
    tts_ttfa_ms: float | None = None
    committed_board_version: int = 0

    def to_payload(self, board_version: int) -> dict[str, Any]:
        """Serialize captured fields into a compact JSON-safe replay dictionary."""
        payload: dict[str, Any] = {
            "board_version": board_version,
            "student_response": self.student_response,
            "whiteboard_update": self.whiteboard_update,
            "inline_feedback": self.inline_feedback,
            "warnings": self.warnings,
        }
        if self.tts_ttfa_ms is not None:
            payload["tts_ttfa_ms"] = self.tts_ttfa_ms
        return payload


class _StreamingTtsCoordinator:
    """Feeds streamed student text into ``TextToSpeech.synthesize_stream`` lazily.

    Early deltas arriving before ``voice_name`` is resolved are buffered in
    ``_text_queue`` so no leading words are dropped. ``close_input()`` MUST be
    called immediately on ``student_response`` so short/trailing clauses start
    synthesizing right away instead of idling past Cloud TTS's 5 s timeout while
    ``inline_feedback`` runs.
    """

    def __init__(
        self,
        *,
        tts_service: TextToSpeech,
        options: _TtsCoordinatorOptions,
        out_queue: asyncio.Queue[TurnStreamEvent | Exception | object],
        capture: _ReplayCapture,
    ) -> None:
        self._tts_service = tts_service
        self._turn_id = options.turn_id
        self._turn_start = options.turn_start
        self._out_queue = out_queue
        self._capture = capture
        self._enabled = options.enabled
        self._model_name = options.model_name
        self._text_queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._voice_name = ""
        self._student_id: str | None = None
        self._input_closed = False
        self._saw_text = False
        self._task: asyncio.Task[None] | None = None
        self._chunk_index = 0
        self.tts_ttfa_ms: float | None = None

    def _start_if_ready(self) -> None:
        if not self._enabled or self._task is not None or not self._voice_name:
            return
        self._task = asyncio.create_task(self._run_synthesis())

    def configure_speaker(self, *, student_id: str | None, voice_name: str | None) -> None:
        """Bind speaker metadata once known and start synthesis if text is queued."""
        if student_id:
            self._student_id = student_id
        if voice_name and not self._voice_name:
            self._voice_name = voice_name.strip()
        self._start_if_ready()

    def feed(self, text: str) -> None:
        """Enqueue a text delta even when speaker metadata has not arrived yet."""
        if not self._enabled or self._input_closed or not text:
            return
        self._saw_text = True
        self._text_queue.put_nowait(text)
        self._start_if_ready()

    def ensure_final_text(self, text: str) -> None:
        """Enqueue full reply text for non-delta paths (e.g. whiteboard mode)."""
        if not self._enabled or self._input_closed or self._saw_text or not text.strip():
            return
        self.feed(text)

    def close_input(self) -> None:
        """Half-close text input so Cloud TTS flushes the final clause immediately."""
        if self._input_closed:
            return
        self._input_closed = True
        self._text_queue.put_nowait(None)

    async def _iter_text(self) -> AsyncIterator[str]:
        while True:
            item = await self._text_queue.get()
            if item is None:
                return
            yield item

    async def _run_synthesis(self) -> None:
        # Custom Voice Design personas already encode accent and cadence; the generic style
        # prompt overrides them in Gemini 3.8 TTS, so omit it unless a per-turn style is set.
        voice_prompt = "" if is_custom_voice_id(self._voice_name) else _TTS_VOICE_PROMPT
        try:
            async for chunk in self._tts_service.synthesize_stream(
                prompt=voice_prompt,
                text_stream=self._iter_text(),
                voice_name=self._voice_name,
                model_name=self._model_name,
            ):
                if not chunk:
                    continue
                if self.tts_ttfa_ms is None:
                    self.tts_ttfa_ms = round((time.perf_counter() - self._turn_start) * 1000.0, 2)
                payload: dict[str, Any] = {
                    "chunk_index": self._chunk_index,
                    "mime_type": "audio/pcm",
                    "sample_rate": PCM_SAMPLE_RATE_HZ,
                    "audio_base64": base64.b64encode(chunk).decode("ascii"),
                }
                if self._student_id:
                    payload["student_id"] = self._student_id
                if self._voice_name:
                    payload["voice_name"] = self._voice_name
                self._chunk_index += 1
                await self._out_queue.put(
                    TurnStreamEvent(
                        type=TurnStreamEventType.STUDENT_AUDIO_CHUNK, turn_id=self._turn_id, payload=payload
                    )
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "session_turn_streaming_tts_failed",
                turn_id=self._turn_id,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            warning_payload = {"code": "tts_unavailable", "message": "Student audio could not be generated."}
            self._capture.warnings.append(warning_payload)
            await self._out_queue.put(
                TurnStreamEvent(type=TurnStreamEventType.WARNING, turn_id=self._turn_id, payload=warning_payload)
            )

    async def finish(self) -> None:
        """Close text input (if still open) and wait for audio chunks to drain."""
        self.close_input()
        if self._task is not None:
            await self._task
        self._capture.tts_ttfa_ms = self.tts_ttfa_ms

    async def abort(self) -> None:
        """Cancel any in-flight synthesis task cleanly."""
        self.close_input()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)


def format_sse_event(event: TurnStreamEvent) -> str:
    """Serialize a typed ``TurnStreamEvent`` into SSE wire format."""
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
    if payload.get("whiteboard_update") is not None:
        events.append(
            TurnStreamEvent(
                type=TurnStreamEventType.WHITEBOARD_UPDATE,
                turn_id=turn_id,
                payload=payload["whiteboard_update"],
            )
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
    done_payload: dict[str, Any] = {"status": "completed", "replayed": True, "board_version": board_version}
    if payload.get("tts_ttfa_ms") is not None:
        done_payload["tts_ttfa_ms"] = payload["tts_ttfa_ms"]
    events.append(TurnStreamEvent(type=TurnStreamEventType.DONE, turn_id=turn_id, payload=done_payload))
    return events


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


async def _close_stream_if_supported(stream: AsyncIterator[TurnStreamEvent]) -> None:
    """Deterministically close async generators so trace contexts exit in the same task."""
    aclose = getattr(stream, "aclose", None)
    if callable(aclose):
        await aclose()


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


async def _cancel_upload_task(upload_task: asyncio.Task[str | None] | None) -> None:
    """Cancel an in-flight artifact upload task safely."""
    if upload_task is not None and not upload_task.done():
        upload_task.cancel()
        await asyncio.gather(upload_task, return_exceptions=True)


async def _await_artifact_upload(
    upload_task: asyncio.Task[str | None] | None,
    *,
    turn_id: str,
    capture: _ReplayCapture,
    out_queue: asyncio.Queue[TurnStreamEvent | Exception | object],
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
        await out_queue.put(TurnStreamEvent(type=TurnStreamEventType.WARNING, turn_id=turn_id, payload=warn_payload))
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


def _build_student_board_update(turn_id: str, student_payload: dict[str, Any]) -> StudentBoardUpdate:
    """Build a ``StudentBoardUpdate`` bundle from a validated ``student_response`` payload."""
    raw_actions = student_payload.get("whiteboard_actions") or []
    return StudentBoardUpdate(
        turn_id=turn_id,
        student_id=str(student_payload.get("student_id") or "student"),
        actions=[WhiteboardAction.model_validate(item) for item in raw_actions],
        focused_element_id=student_payload.get("focused_element_id"),
        fallback_triggered=bool(student_payload.get("fallback_triggered", False)),
    )


@dataclass(slots=True)
class _TurnStreamRunner:
    """Coordinates orchestrator events, whiteboard commits, lazy TTS, and lease finalization."""

    params: SessionTurnParams
    orchestrator: ClassroomOrchestrator
    database_service: DatabaseService
    tts: _StreamingTtsCoordinator
    capture: _ReplayCapture
    out_queue: asyncio.Queue[TurnStreamEvent | Exception | object]
    upload_task: asyncio.Task[str | None] | None = None
    finalized: bool = False

    async def _handle_blocked(self, event: TurnStreamEvent) -> None:
        await _cancel_upload_task(self.upload_task)
        await self.tts.abort()
        self.finalized = True
        await _finalize_turn(self.database_service, self.params, TurnStatus.BLOCKED)
        await self.out_queue.put(
            TurnStreamEvent(
                type=TurnStreamEventType.GUARDRAIL_BLOCKED,
                turn_id=self.params.body.turn_id,
                payload={**event.payload, "board_version": self.params.board_version},
            )
        )
        await self.out_queue.put(
            TurnStreamEvent(
                type=TurnStreamEventType.DONE,
                turn_id=self.params.body.turn_id,
                payload={"status": "blocked", "board_version": self.params.board_version},
            )
        )

    async def _handle_delta(self, event: TurnStreamEvent) -> None:
        self.tts.configure_speaker(
            student_id=event.payload.get("student_id"),
            voice_name=event.payload.get("voice_name"),
        )
        self.tts.feed(str(event.payload.get("delta", "")))
        await self.out_queue.put(event)

    async def _emit_whiteboard_outcome(self, outcome: WhiteboardCommitOutcome) -> None:
        """Emit the appropriate whiteboard SSE event from a post-LLM Tx 2 commit outcome."""
        self.capture.committed_board_version = outcome.board_version
        turn_id = self.params.body.turn_id
        if outcome.conflict_payload is not None:
            event = TurnStreamEvent(
                type=TurnStreamEventType.WHITEBOARD_CONFLICT,
                turn_id=turn_id,
                payload=outcome.conflict_payload.model_dump(mode="json"),
            )
            await self.out_queue.put(event)
        elif outcome.update_payload is not None:
            update_dict = outcome.update_payload.model_dump(mode="json")
            self.capture.whiteboard_update = update_dict
            await self.out_queue.put(
                TurnStreamEvent(type=TurnStreamEventType.WHITEBOARD_UPDATE, turn_id=turn_id, payload=update_dict)
            )

    async def _resolve_student_sketches(self, student_update: StudentBoardUpdate) -> StudentBoardUpdate:
        """Compile pending student sketch ops outside DB locks using current board context."""
        wb = self.params.whiteboard_context
        existing_elements = wb.current_elements if wb is not None else ()
        snapshot_bytes = self.params.snapshot_bytes if self.params.body.freehand_changed else None
        sketch_res = await resolve_sketch_actions(
            student_update.actions,
            self.params.sketch_compiler,
            SketchResolutionOptions(
                existing_elements=existing_elements,
                representation_rules=self.params.representation_rules,
                board_snapshot_bytes=snapshot_bytes,
                board_snapshot_mime=self.params.body.snapshot_mime_type.value,
            ),
        )
        return StudentBoardUpdate(
            turn_id=student_update.turn_id,
            student_id=student_update.student_id,
            actions=sketch_res.actions,
            focused_element_id=student_update.focused_element_id,
            fallback_triggered=student_update.fallback_triggered or sketch_res.fallback_triggered,
        )

    async def _commit_whiteboard_post_llm(self, student_payload: dict[str, Any]) -> None:
        """Await optional artifact upload and run short Tx 2 persisting teacher+student board ops."""
        has_student_meta = student_payload.get("whiteboard_actions") is not None or bool(
            student_payload.get("fallback_triggered")
        )
        if not _has_teacher_board_delta(self.params.body) and not has_student_meta:
            return
        turn_id = self.params.body.turn_id
        artifact_key = await _await_artifact_upload(
            self.upload_task,
            turn_id=turn_id,
            capture=self.capture,
            out_queue=self.out_queue,
        )
        resolved_student_update = await self._resolve_student_sketches(
            _build_student_board_update(turn_id, student_payload)
        )
        outcome = await commit_board_turn_with_payload(
            self.database_service,
            self.params.run_id,
            teacher_update=_build_teacher_board_update(self.params, artifact_key),
            student_update=resolved_student_update,
        )
        await self._emit_whiteboard_outcome(outcome)

    async def _handle_student_response(self, event: TurnStreamEvent) -> None:
        self.capture.student_response = event.payload
        await self.out_queue.put(event)
        # Start TTS before sketch compilation + Tx 2 commit so dialogue audio begins immediately.
        self.tts.configure_speaker(
            student_id=event.payload.get("student_id"),
            voice_name=event.payload.get("voice_name"),
        )
        self.tts.ensure_final_text(str(event.payload.get("text", "")))
        # Close TTS input immediately so short/trailing clauses flush before sketch/inline_feedback run.
        self.tts.close_input()
        await self._commit_whiteboard_post_llm(event.payload)

    async def _handle_done(self, event: TurnStreamEvent) -> None:
        await self.tts.finish()
        done_status = str(event.payload.get("status", "completed"))
        is_failed = done_status == "failed"
        final_version = self.capture.committed_board_version
        done_payload = {**event.payload, "board_version": final_version}
        if not is_failed and self.tts.tts_ttfa_ms is not None:
            done_payload["tts_ttfa_ms"] = self.tts.tts_ttfa_ms
        self.finalized = True
        await _finalize_turn(
            self.database_service,
            self.params,
            TurnStatus.FAILED if is_failed else TurnStatus.COMPLETED,
            None if is_failed else self.capture.to_payload(final_version),
        )
        await self.out_queue.put(
            TurnStreamEvent(type=TurnStreamEventType.DONE, turn_id=self.params.body.turn_id, payload=done_payload)
        )

    async def _handle_event(self, event: TurnStreamEvent) -> bool:
        if event.type == TurnStreamEventType.GUARDRAIL_BLOCKED:
            await self._handle_blocked(event)
            return True
        if event.type == TurnStreamEventType.STUDENT_TEXT_DELTA:
            await self._handle_delta(event)
            return False
        if event.type == TurnStreamEventType.STUDENT_RESPONSE:
            await self._handle_student_response(event)
            return False
        if event.type == TurnStreamEventType.INLINE_FEEDBACK:
            self.capture.inline_feedback = list(event.payload.get("items", []))
            await self.out_queue.put(event)
            return False
        if event.type == TurnStreamEventType.WARNING:
            self.capture.warnings.append(event.payload)
            await self.out_queue.put(event)
            return False
        if event.type == TurnStreamEventType.DONE:
            await self._handle_done(event)
            return True
        await self.out_queue.put(event)
        return False

    async def run(self) -> None:
        """Consume orchestrator stream, relay events + TTS chunks, and release lease safely."""
        self.upload_task = _spawn_artifact_upload(self.params)
        turn_request = TurnRequest(
            run_id=self.params.run_id,
            user_id=self.params.user_id,
            scenario_id=self.params.scenario_id,
            turn_id=self.params.body.turn_id,
            teacher_text=self.params.body.teacher_text,
            teacher_audio=self.params.audio_bytes,
            teacher_audio_mime_type=self.params.body.audio_mime_type,
            target_agent_id=self.params.body.target_agent_id,
            whiteboard=self.params.whiteboard_context,
        )
        stream = self.orchestrator.stream_turn(turn_request)
        try:
            async for event in stream:
                if await self._handle_event(event):
                    return
        except Exception as exc:  # noqa: BLE001
            await _cancel_upload_task(self.upload_task)
            await self.tts.abort()
            logger.error(
                "session_turn_failed",
                run_id=self.params.run_id,
                turn_id=self.params.body.turn_id,
                error_type=type(exc).__name__,
                error=str(exc),
                exc_info=True,
            )
            self.finalized = True
            await _finalize_turn(self.database_service, self.params, TurnStatus.FAILED)
            await self.out_queue.put(
                TurnStreamEvent(
                    type=TurnStreamEventType.ERROR,
                    turn_id=self.params.body.turn_id,
                    payload={"message": "Turn execution failed.", "board_version": self.params.board_version},
                )
            )
            await self.out_queue.put(
                TurnStreamEvent(
                    type=TurnStreamEventType.DONE,
                    turn_id=self.params.body.turn_id,
                    payload={"status": "failed", "board_version": self.params.board_version},
                )
            )
        finally:
            await _close_stream_if_supported(stream)
            await _cancel_upload_task(self.upload_task)
            await self.tts.abort()
            if not self.finalized:
                await _safe_finalize_failed(self.database_service, self.params)
            await self.out_queue.put(_STREAM_END)


async def execute_session_turn_events(
    params: SessionTurnParams,
    *,
    orchestrator: ClassroomOrchestrator,
    tts_service: TextToSpeech,
    database_service: DatabaseService,
) -> AsyncIterator[TurnStreamEvent]:
    """Execute or replay one classroom turn with interleaved lazy streaming PCM TTS."""
    if params.lease.state == TurnLeaseState.REPLAY:
        for replay_event in _build_replay_events(params):
            yield replay_event
        return

    out_queue: asyncio.Queue[TurnStreamEvent | Exception | object] = asyncio.Queue()
    capture = _ReplayCapture(committed_board_version=params.board_version)
    tts = _StreamingTtsCoordinator(
        tts_service=tts_service,
        options=_TtsCoordinatorOptions(
            turn_id=params.body.turn_id,
            turn_start=time.perf_counter(),
            enabled=params.body.include_audio,
            model_name=params.tts_model_name,
        ),
        out_queue=out_queue,
        capture=capture,
    )
    runner = _TurnStreamRunner(
        params=params,
        orchestrator=orchestrator,
        database_service=database_service,
        tts=tts,
        capture=capture,
        out_queue=out_queue,
    )
    producer = asyncio.create_task(runner.run())
    try:
        while True:
            item = await out_queue.get()
            if item is _STREAM_END:
                return
            if isinstance(item, TurnStreamEvent):
                yield item
    finally:
        await tts.abort()
        if not producer.done():
            producer.cancel()
        await asyncio.gather(producer, return_exceptions=True)
