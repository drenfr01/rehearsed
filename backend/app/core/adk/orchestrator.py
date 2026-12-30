"""Stateless Google ADK implementation of the ``ClassroomOrchestrator`` protocol."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.apps.app import App
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService
from google.adk.sessions.base_session_service import GetSessionConfig
from google.genai import types

from app.core.adk.classroom_agent import (
    EMPTY_STUDENT_REPLY_FALLBACK,
    GeminiModelFactory,
    StudentAgentBuildRequest,
    _default_model_factory,
    build_student_agent,
    build_student_display_name_map,
    extract_non_thought_text,
    extract_recent_history,
)
from app.core.adk.inline_feedback import InlineFeedbackRequest, generate_and_persist_inline_feedback
from app.core.adk.models import build_thinking_config, build_vertex_client
from app.core.adk.routing import fast_path_select_student, route_student_with_llm
from app.core.adk.snapshot import load_turn_snapshot
from app.core.adk.telemetry import adk_trace_context
from app.core.adk.types import (
    HistorySummary,
    InlineFeedbackEntry,
    RoutingDecision,
    ScenarioTurnSnapshot,
    SessionMessageEntry,
    SessionSnapshot,
    StudentProfile,
    resolve_agent_config,
)
from app.core.adk.voice_ingress import VoiceIngressRequest, transcribe_and_route_audio
from app.core.config import settings
from app.core.domain import TurnRequest, TurnStreamEvent, TurnStreamEventType
from app.core.logging import logger
from app.core.tasks import BackgroundTaskRegistry, background_task_registry
from app.core.whiteboard.engine import (
    check_pedagogical_alignment,
    extract_fallback_dialogue,
    validate_student_whiteboard_output,
)
from app.core.whiteboard.schemas import build_turn_response_schema
from app.models.agent_llm_config import AgentType, ThinkingLevel
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import SimulationSessionRepository

ADK_APP_NAME = "rehearsed_classroom"
_INLINE_FEEDBACK_WAIT_SECONDS = 12.0


@dataclass(slots=True)
class _TurnAccumulator:
    """Mutable per-turn telemetry and streamed text buffer."""

    turn_start: float
    student_start: float | None = None
    student_ttft_ms: float | None = None
    student_total_ms: float | None = None
    stt_ms: float | None = None
    chunks: list[str] = field(default_factory=list)
    final_text: str = ""
    router_ms: float = 0.0
    used_fast_path: bool = False
    prompt_tokens: int = 0
    completion_tokens: int = 0
    thoughts_tokens: int = 0
    cached_tokens: int = 0

    def record_usage(self, event: Event) -> None:
        """Capture token usage counters from an ADK event when present."""
        usage = event.usage_metadata
        if usage is None:
            return
        self.prompt_tokens = getattr(usage, "prompt_token_count", None) or self.prompt_tokens
        self.completion_tokens = getattr(usage, "candidates_token_count", None) or self.completion_tokens
        self.thoughts_tokens = getattr(usage, "thoughts_token_count", None) or self.thoughts_tokens
        self.cached_tokens = getattr(usage, "cached_content_token_count", None) or self.cached_tokens


def _event_text(event: Event) -> str:
    """Extract concatenated visible text (excluding thought parts) from an ADK event."""
    if event.content is None:
        return ""
    return extract_non_thought_text(event.content.parts)


def _normalize_persisted_model_text(text: str) -> str:
    """Unwrap constrained-decoded whiteboard JSON so reload/export/summary see spoken dialogue."""
    stripped = text.strip()
    if not stripped.startswith("{"):
        return text
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return text
    if isinstance(parsed, dict) and isinstance(parsed.get("dialogue"), str) and "whiteboard_actions" in parsed:
        return parsed["dialogue"].strip() or text
    return text


def _extract_event_messages(event: Event) -> list[dict[str, Any]]:
    """Extract finalized text or Live voice transcription entries from an ADK event."""
    if event.partial is True:
        return []
    metadata = dict(event.custom_metadata or {})
    entries: list[dict[str, Any]] = []

    input_tx = getattr(event, "input_transcription", None)
    if input_tx and input_tx.text and getattr(input_tx, "finished", True) is not False:
        entries.append({"author": "user", "text": input_tx.text, "metadata": metadata})

    output_tx = getattr(event, "output_transcription", None)
    if output_tx and output_tx.text and getattr(output_tx, "finished", True) is not False:
        entries.append({"author": event.author, "text": output_tx.text, "metadata": metadata})
    elif not entries:
        text = _event_text(event)
        if text:
            if event.author != "user":
                text = _normalize_persisted_model_text(text)
            entries.append({"author": event.author, "text": text, "metadata": metadata})
    return entries


def _build_user_content(request: TurnRequest) -> types.Content:
    """Construct text-only ``Content`` persisted to ``adk.events`` (raw images stay transient)."""
    parts: list[types.Part] = []
    if request.teacher_text:
        parts.append(types.Part(text=request.teacher_text))
    if request.whiteboard and request.whiteboard.narrated_board:
        parts.append(types.Part(text=f"[Whiteboard] {request.whiteboard.narrated_board}"))
    if request.whiteboard and request.whiteboard.snapshot_key:
        parts.append(types.Part(text=f"[Whiteboard Snapshot] {request.whiteboard.snapshot_key}"))
    if not parts:
        parts.append(types.Part(text=""))
    return types.Content(role="user", parts=parts)


def _build_run_config(turn_id: str) -> RunConfig:
    """Construct native ADK ``RunConfig`` with bounded history window and turn ID metadata."""
    return RunConfig(
        streaming_mode=StreamingMode.SSE,
        get_session_config=GetSessionConfig(num_recent_events=settings.ADK_MAX_HISTORY_EVENTS),
        custom_metadata={"parent_turn_id": turn_id},
    )


@dataclass(frozen=True, slots=True)
class _WhiteboardTurnMeta:
    """Validated whiteboard outcome attached to ``student_response`` and telemetry."""

    actions: list[dict[str, Any]] = field(default_factory=list)
    focused_element_id: str | None = None
    fallback_triggered: bool = False
    pedagogical_flags: list[str] = field(default_factory=list)


def _build_student_response_event(
    *,
    turn_id: str,
    student: StudentProfile,
    reply_text: str,
    acc: _TurnAccumulator,
    whiteboard_meta: _WhiteboardTurnMeta | None = None,
) -> TurnStreamEvent:
    """Build the ``student_response`` SSE event with strictly separated latency telemetry."""
    base_start = acc.student_start if acc.student_start is not None else acc.turn_start
    total_ms = (
        acc.student_total_ms
        if acc.student_total_ms is not None
        else round((time.perf_counter() - base_start) * 1000.0, 2)
    )
    telemetry: dict[str, Any] = {
        "router_ms": acc.router_ms,
        "used_fast_path": acc.used_fast_path,
        "student_ttft_ms": acc.student_ttft_ms if acc.student_ttft_ms is not None else total_ms,
        "student_total_ms": total_ms,
        "prompt_tokens": acc.prompt_tokens,
        "completion_tokens": acc.completion_tokens,
        "thoughts_tokens": acc.thoughts_tokens,
        "cached_tokens": acc.cached_tokens,
    }
    if acc.stt_ms is not None:
        telemetry["stt_ms"] = acc.stt_ms
    payload: dict[str, Any] = {
        "student_id": student.id,
        "student_name": student.name,
        "display_text_color": student.display_text_color,
        "voice_name": student.voice_name,
        "text": reply_text,
        "telemetry": telemetry,
    }
    if whiteboard_meta is not None:
        payload["whiteboard_actions"] = whiteboard_meta.actions
        payload["focused_element_id"] = whiteboard_meta.focused_element_id
        payload["fallback_triggered"] = whiteboard_meta.fallback_triggered
        payload["pedagogical_flags"] = whiteboard_meta.pedagogical_flags
    return TurnStreamEvent(type=TurnStreamEventType.STUDENT_RESPONSE, turn_id=turn_id, payload=payload)


@dataclass(frozen=True, slots=True)
class ADKOrchestratorDeps:
    """Injected boundary dependencies for ``ADKClassroomOrchestrator``."""

    database_service: DatabaseService
    session_service: BaseSessionService
    genai_client: genai.Client | None = None
    task_registry: BackgroundTaskRegistry = background_task_registry
    model_factory: GeminiModelFactory = _default_model_factory


class ADKClassroomOrchestrator:
    """Stateless single-agent ADK classroom engine satisfying ``ClassroomOrchestrator``."""

    def __init__(self, deps: ADKOrchestratorDeps) -> None:
        """Initialize the orchestrator with injected DB, ADK session, and model clients."""
        self._db = deps.database_service
        self._session_service = deps.session_service
        self._genai_client = deps.genai_client
        self._task_registry = deps.task_registry
        self._model_factory = deps.model_factory

    def _client(self) -> genai.Client:
        """Return the injected ``genai.Client`` or construct a default Vertex client."""
        if self._genai_client is not None:
            return self._genai_client
        return build_vertex_client()

    async def _resolve_audio_ingress(
        self,
        request: TurnRequest,
        snapshot: ScenarioTurnSnapshot,
        client: genai.Client,
        recent_history: list[HistorySummary],
        acc: _TurnAccumulator,
    ) -> tuple[TurnRequest, TurnStreamEvent | None]:
        """Run single-call Gemini audio ingress when ``request.teacher_audio`` is present."""
        if not request.teacher_audio:
            return request, None
        cfg = resolve_agent_config(snapshot.agent_configs, AgentType.VOICE_INGRESS)
        ingress = await transcribe_and_route_audio(
            VoiceIngressRequest(
                audio_bytes=request.teacher_audio,
                mime_type=request.teacher_audio_mime_type,
                model_name=cfg.model_name,
                thinking_level=cfg.thinking_level,
                students=snapshot.students,
                recent_history=recent_history,
                explicit_target_student_id=request.target_agent_id,
            ),
            client=client,
        )
        acc.stt_ms = ingress.stt_ms
        resolved_target = request.target_agent_id or ingress.target_student_id
        effective_request = TurnRequest(
            run_id=request.run_id,
            user_id=request.user_id,
            scenario_id=request.scenario_id,
            turn_id=request.turn_id,
            teacher_text=ingress.utterance_text,
            target_agent_id=resolved_target,
            whiteboard=request.whiteboard,
        )
        transcribed_event = TurnStreamEvent(
            type=TurnStreamEventType.UTTERANCE_TRANSCRIBED,
            turn_id=request.turn_id,
            payload={
                "text": ingress.utterance_text,
                "target_student_id": resolved_target,
                "stt_ms": ingress.stt_ms,
            },
        )
        return effective_request, transcribed_event

    async def _load_router_history(
        self,
        request: TurnRequest,
        snapshot: ScenarioTurnSnapshot,
    ) -> list[HistorySummary]:
        """Fetch only the recent event tail needed by the LLM router."""
        session = await self._session_service.get_session(
            app_name=ADK_APP_NAME,
            user_id=str(request.user_id),
            session_id=request.run_id,
            config=GetSessionConfig(num_recent_events=settings.ADK_MAX_HISTORY_EVENTS),
        )
        if session is None or not session.events:
            return []
        return extract_recent_history(
            session.events,
            student_names=build_student_display_name_map(snapshot.students),
        )

    async def _select_student(
        self,
        request: TurnRequest,
        snapshot: ScenarioTurnSnapshot,
        client: genai.Client,
    ) -> RoutingDecision:
        """Select the responding student via 0 ms fast path or Gemini Decision 2 / fallback."""
        teacher_text = request.teacher_text or ""
        fast = fast_path_select_student(
            teacher_text,
            snapshot.students,
            target_agent_id=request.target_agent_id,
        )
        if fast is not None:
            logger.info("adk_student_routed", student_id=fast.id, router_ms=0.0, used_fast_path=True)
            return RoutingDecision(selected_student=fast, router_ms=0.0, used_fast_path=True)

        recent_history = await self._load_router_history(request, snapshot)
        router_cfg = resolve_agent_config(snapshot.agent_configs, AgentType.STUDENT_CHOICE_AGENT)
        return await route_student_with_llm(
            client=client,
            model_name=router_cfg.model_name,
            teacher_text=teacher_text,
            students=snapshot.students,
            recent_history=recent_history,
            thinking_level=router_cfg.thinking_level,
        )

    async def _await_inline_feedback(self, task: asyncio.Task[list[str] | None], turn_id: str) -> TurnStreamEvent:
        """Await the disconnect-safe inline feedback task and convert to an SSE event."""
        try:
            items = await asyncio.wait_for(asyncio.shield(task), timeout=_INLINE_FEEDBACK_WAIT_SECONDS)
        except TimeoutError:
            return TurnStreamEvent(
                type=TurnStreamEventType.WARNING,
                turn_id=turn_id,
                payload={"code": "inline_feedback_timeout", "message": "Inline feedback is still processing."},
            )
        if items is None:
            return TurnStreamEvent(
                type=TurnStreamEventType.WARNING,
                turn_id=turn_id,
                payload={"code": "inline_feedback_unavailable", "message": "Inline feedback could not be generated."},
            )
        return TurnStreamEvent(type=TurnStreamEventType.INLINE_FEEDBACK, turn_id=turn_id, payload={"items": items})

    def _spawn_inline_feedback(
        self,
        *,
        snapshot: ScenarioTurnSnapshot,
        request: TurnRequest,
        selected_student: StudentProfile,
        reply_text: str,
        recent_history: list[HistorySummary],
        client: genai.Client,
    ) -> asyncio.Task[list[str] | None] | None:
        """Start disconnect-safe inline feedback generation when enabled on a persisted run."""
        if (
            not snapshot.in_the_moment_feedback_enabled
            or snapshot.inline_feedback_config is None
            or not snapshot.has_persisted_run
        ):
            return None
        cfg = resolve_agent_config(snapshot.agent_configs, AgentType.INLINE_FEEDBACK)
        feedback_request = InlineFeedbackRequest(
            session_id=request.run_id,
            turn_id=request.turn_id,
            model_name=cfg.model_name,
            thinking_level=cfg.thinking_level,
            config=snapshot.inline_feedback_config,
            teacher_text=request.teacher_text or "",
            student_name=selected_student.name,
            student_reply=reply_text,
            recent_history=recent_history,
            student_names=build_student_display_name_map(snapshot.students),
        )
        return self._task_registry.spawn(
            generate_and_persist_inline_feedback(feedback_request, client=client, database_service=self._db),
            name=f"inline_feedback:{request.run_id}:{request.turn_id}",
        )

    def _log_non_stop_event(self, event: Event, turn_id: str) -> None:
        """Emit a structured warning when a non-partial model event reports an error or non-STOP finish."""
        if event.partial:
            return
        has_non_stop = event.finish_reason is not None and event.finish_reason != types.FinishReason.STOP
        if not event.error_code and not has_non_stop:
            return
        logger.warning(
            "adk_model_event_non_stop",
            turn_id=turn_id,
            error_code=str(event.error_code) if event.error_code else None,
            error_message=event.error_message,
            finish_reason=str(event.finish_reason) if event.finish_reason else None,
        )

    def _handle_model_event(
        self,
        *,
        event: Event,
        turn_id: str,
        whiteboard_enabled: bool,
        acc: _TurnAccumulator,
        selected_student: StudentProfile | None = None,
    ) -> TurnStreamEvent | None:
        """Process one ADK event into an optional SSE delta event and update telemetry."""
        acc.record_usage(event)
        self._log_non_stop_event(event, turn_id)
        text = _event_text(event)
        if not text:
            return None
        base_start = acc.student_start if acc.student_start is not None else acc.turn_start
        if not event.partial:
            acc.final_text = text
            acc.student_total_ms = round((time.perf_counter() - base_start) * 1000.0, 2)
            return None
        if acc.student_ttft_ms is None:
            acc.student_ttft_ms = round((time.perf_counter() - base_start) * 1000.0, 2)
        acc.chunks.append(text)
        if whiteboard_enabled:
            return None
        payload: dict[str, Any] = {"delta": text}
        if selected_student is not None:
            payload["student_id"] = selected_student.id
            payload["student_name"] = selected_student.name
            payload["voice_name"] = selected_student.voice_name
        return TurnStreamEvent(type=TurnStreamEventType.STUDENT_TEXT_DELTA, turn_id=turn_id, payload=payload)

    async def _run_student_stream(
        self,
        *,
        request: TurnRequest,
        snapshot: ScenarioTurnSnapshot,
        selected_student: StudentProfile,
        client: genai.Client,
        acc: _TurnAccumulator,
        prior_history_sink: list[HistorySummary],
    ) -> AsyncGenerator[TurnStreamEvent]:
        """Run a single student ``LlmAgent`` inside a managed ADK ``Runner`` context."""
        wb = request.whiteboard
        # Send snapshot image bytes transiently ONLY when freehand ink changed (zero vision tokens otherwise).
        image_bytes = wb.image_bytes if (wb is not None and wb.freehand_changed) else None
        image_mime = wb.image_mime_type if wb is not None else "image/png"
        active_ids = tuple(str(el["id"]) for el in (wb.current_elements if wb else []) if el.get("id"))
        student_agent = build_student_agent(
            StudentAgentBuildRequest(
                student=selected_student,
                snapshot=snapshot,
                genai_client=client,
                model_factory=self._model_factory,
                active_element_ids=active_ids,
                current_turn_image_bytes=image_bytes,
                current_turn_image_mime_type=image_mime,
                prior_history_sink=prior_history_sink,
            )
        )
        app = App(name=ADK_APP_NAME, root_agent=student_agent)
        acc.student_start = time.perf_counter()
        async with Runner(app=app, session_service=self._session_service, auto_create_session=True) as runner:
            async for event in runner.run_async(
                user_id=str(request.user_id),
                session_id=request.run_id,
                new_message=_build_user_content(request),
                run_config=_build_run_config(request.turn_id),
            ):
                stream_event = self._handle_model_event(
                    event=event,
                    turn_id=request.turn_id,
                    whiteboard_enabled=snapshot.whiteboard_enabled,
                    acc=acc,
                    selected_student=selected_student,
                )
                if stream_event is not None:
                    yield stream_event

    def _trace_metadata(self, snapshot: ScenarioTurnSnapshot, turn_id: str) -> dict[str, str]:
        """Build IRB-safe trace metadata dict for a classroom turn."""
        return {
            "app_version": snapshot.app_version,
            "prompt_template_version": snapshot.prompt_template_version,
            "scenario_name": snapshot.scenario_name,
            "turn_id": turn_id,
        }

    def _empty_transcript_events(self, turn_id: str) -> list[TurnStreamEvent]:
        """Build terminal ``error`` + ``done`` events for silent/empty audio recordings."""
        return [
            TurnStreamEvent(
                type=TurnStreamEventType.ERROR,
                turn_id=turn_id,
                payload={
                    "code": "empty_transcript",
                    "message": "Could not hear speech in the recording. Please try again.",
                },
            ),
            TurnStreamEvent(type=TurnStreamEventType.DONE, turn_id=turn_id, payload={"status": "failed"}),
        ]

    async def _prepare_effective_request(
        self,
        request: TurnRequest,
        snapshot: ScenarioTurnSnapshot,
        client: genai.Client,
        acc: _TurnAccumulator,
    ) -> tuple[TurnRequest, list[TurnStreamEvent], bool]:
        """Resolve audio ingress (if any) before student routing."""
        events: list[TurnStreamEvent] = []
        if not request.teacher_audio:
            return request, events, False
        recent_history = await self._load_router_history(request, snapshot)
        effective_request, transcribed_event = await self._resolve_audio_ingress(
            request, snapshot, client, recent_history, acc
        )
        if transcribed_event is not None:
            events.append(transcribed_event)
            if not (effective_request.teacher_text or "").strip():
                events.extend(self._empty_transcript_events(effective_request.turn_id))
                return effective_request, events, True
        return effective_request, events, False

    def _resolve_reply_text(self, acc: _TurnAccumulator, request: TurnRequest, student: StudentProfile) -> str:
        """Return visible student reply text or a safe fallback if the model emitted empty output."""
        reply_text = (acc.final_text or "".join(acc.chunks)).strip()
        if reply_text:
            return reply_text
        logger.warning(
            "adk_empty_student_reply",
            run_id=request.run_id,
            turn_id=request.turn_id,
            student_id=student.id,
        )
        return EMPTY_STUDENT_REPLY_FALLBACK

    async def _retry_whiteboard_json(
        self,
        *,
        client: genai.Client,
        snapshot: ScenarioTurnSnapshot,
        raw_reply: str,
        errors: list[str],
        active_ids: tuple[str, ...],
    ) -> str | None:
        """Issue one fast self-correction retry when Tier-1 whiteboard validation fails."""
        cfg = snapshot.agent_configs.get(AgentType.STUDENT_AGENT.value)
        model_name = cfg.model_name if cfg is not None else settings.LLM_MODEL
        prompt = (
            "Repair this student whiteboard JSON response so it strictly satisfies the schema.\n"
            f"Validation errors: {'; '.join(errors)}\n"
            f"Previous output: {raw_reply[:1500]}"
        )
        try:
            response = await client.aio.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_json_schema=build_turn_response_schema(active_ids),
                    temperature=0.0,
                    max_output_tokens=settings.MAX_OUTPUT_TOKENS_STUDENT_WHITEBOARD,
                    thinking_config=build_thinking_config(ThinkingLevel.MINIMAL, include_thoughts=False),
                ),
            )
            return response.text
        except Exception as exc:  # noqa: BLE001
            logger.warning("whiteboard_retry_failed", error_type=type(exc).__name__, error=str(exc))
            return None

    async def _finalize_whiteboard_reply(
        self,
        *,
        raw_reply: str,
        request: TurnRequest,
        snapshot: ScenarioTurnSnapshot,
        client: genai.Client,
    ) -> tuple[str, _WhiteboardTurnMeta | None]:
        """Run Tier-1 validation (+1 retry -> dialogue-only fallback) and Tier-2 soft checks."""
        if not snapshot.whiteboard_enabled:
            return raw_reply, None
        elements = request.whiteboard.current_elements if request.whiteboard else []
        active_ids = tuple(str(el["id"]) for el in elements if el.get("id"))
        active_id_set = set(active_ids)

        validation = validate_student_whiteboard_output(raw_reply, active_id_set)
        if not validation.ok:
            repaired = await self._retry_whiteboard_json(
                client=client,
                snapshot=snapshot,
                raw_reply=raw_reply,
                errors=validation.errors,
                active_ids=active_ids,
            )
            if repaired is not None:
                validation = validate_student_whiteboard_output(repaired, active_id_set)

        if not validation.ok or validation.output is None:
            logger.warning(
                "whiteboard_fallback_triggered",
                run_id=request.run_id,
                turn_id=request.turn_id,
                errors=validation.errors,
            )
            return extract_fallback_dialogue(raw_reply), _WhiteboardTurnMeta(fallback_triggered=True)

        output = validation.output
        flags = check_pedagogical_alignment(
            output,
            representation_rules=snapshot.representation_rules,
            existing_elements=elements,
        )
        actions = [action.model_dump(mode="json", exclude_none=True) for action in output.whiteboard_actions]
        logger.info(
            "whiteboard_turn_validated",
            run_id=request.run_id,
            turn_id=request.turn_id,
            action_count=len(actions),
            focused_element_id=output.focused_element_id,
            pedagogical_flags=flags,
            fallback_triggered=False,
        )
        return output.dialogue, _WhiteboardTurnMeta(
            actions=actions,
            focused_element_id=output.focused_element_id,
            fallback_triggered=False,
            pedagogical_flags=flags,
        )

    async def stream_turn(self, request: TurnRequest) -> AsyncIterator[TurnStreamEvent]:
        """Execute a classroom text or audio turn via ADK and yield typed SSE streaming events."""
        acc = _TurnAccumulator(turn_start=time.perf_counter())
        snapshot = await load_turn_snapshot(self._db, request)
        client = self._client()
        prior_history: list[HistorySummary] = []

        with adk_trace_context(
            run_id=request.run_id,
            research_subject_id=snapshot.research_subject_id,
            metadata=self._trace_metadata(snapshot, request.turn_id),
        ):
            effective_request, pre_events, halted = await self._prepare_effective_request(
                request, snapshot, client, acc
            )
            for event in pre_events:
                yield event
            if halted:
                return

            decision = await self._select_student(effective_request, snapshot, client)
            acc.router_ms = decision.router_ms
            acc.used_fast_path = decision.used_fast_path
            selected_student = decision.selected_student

            async with aclosing(
                self._run_student_stream(
                    request=effective_request,
                    snapshot=snapshot,
                    selected_student=selected_student,
                    client=client,
                    acc=acc,
                    prior_history_sink=prior_history,
                )
            ) as model_stream:
                async for stream_event in model_stream:
                    yield stream_event

            raw_reply = self._resolve_reply_text(acc, effective_request, selected_student)
            reply_text, whiteboard_meta = await self._finalize_whiteboard_reply(
                raw_reply=raw_reply,
                request=effective_request,
                snapshot=snapshot,
                client=client,
            )
            feedback_task = self._spawn_inline_feedback(
                snapshot=snapshot,
                request=effective_request,
                selected_student=selected_student,
                reply_text=reply_text,
                recent_history=prior_history,
                client=client,
            )
        yield _build_student_response_event(
            turn_id=effective_request.turn_id,
            student=selected_student,
            reply_text=reply_text,
            acc=acc,
            whiteboard_meta=whiteboard_meta,
        )
        if feedback_task is not None:
            yield await self._await_inline_feedback(feedback_task, effective_request.turn_id)
        yield TurnStreamEvent(
            type=TurnStreamEventType.DONE, turn_id=effective_request.turn_id, payload={"status": "completed"}
        )

    async def get_session_snapshot_typed(self, run_id: str, user_id: int) -> SessionSnapshot:
        """Return typed ADK conversation events plus persisted ``public.inline_feedback`` records."""
        session = await self._session_service.get_session(
            app_name=ADK_APP_NAME,
            user_id=str(user_id),
            session_id=run_id,
        )
        messages: list[SessionMessageEntry] = []
        if session is not None:
            for event in session.events:
                for entry in _extract_event_messages(event):
                    messages.append(
                        SessionMessageEntry(
                            author=str(entry["author"]),
                            text=str(entry["text"]),
                            metadata=dict(entry.get("metadata") or {}),
                        )
                    )
        async with self._db.session() as db_session:
            feedback_rows = await SimulationSessionRepository(db_session).list_inline_feedback(run_id)
        feedback_entries = [
            InlineFeedbackEntry(turn_id=row.turn_id, status=str(row.status), items=list(row.feedback_items))
            for row in feedback_rows
        ]
        return SessionSnapshot(run_id=run_id, messages=messages, inline_feedback=feedback_entries)

    async def get_session_snapshot(self, run_id: str, user_id: int) -> dict[str, Any]:
        """Return ADK conversation events plus persisted ``public.inline_feedback`` as a dict."""
        return (await self.get_session_snapshot_typed(run_id, user_id)).to_dict()

    async def clear_session(self, run_id: str, user_id: int) -> None:
        """Delete the stored ADK session and persisted inline feedback for ``run_id``."""
        existing = await self._session_service.get_session(
            app_name=ADK_APP_NAME,
            user_id=str(user_id),
            session_id=run_id,
            config=GetSessionConfig(num_recent_events=0),
        )
        if existing is not None:
            await self._session_service.delete_session(
                app_name=ADK_APP_NAME,
                user_id=str(user_id),
                session_id=run_id,
            )
            logger.info("adk_session_cleared", run_id=run_id, user_id=user_id)
        async with self._db.unit_of_work() as uow:
            await uow.simulation_sessions.delete_inline_feedback(run_id)
