"""Stateless Google ADK implementation of the ``ClassroomOrchestrator`` protocol."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.apps.app import App, EventsCompactionConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.events import Event
from google.adk.integrations.model_armor import ModelArmorConfig, ModelArmorPlugin
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, Session
from google.cloud.modelarmor_v1 import (
    FilterMatchState,
    InvocationResult,
    ModelArmorAsyncClient,
    SanitizeUserPromptRequest,
)
from google.cloud.modelarmor_v1 import types as modelarmor_types
from google.genai import types

from app.core.adk.classroom_agent import (
    ClassroomTurnAgent,
    GeminiModelFactory,
    _default_model_factory,
    extract_non_thought_text,
    extract_recent_history,
)
from app.core.adk.inline_feedback import InlineFeedbackRequest, generate_and_persist_inline_feedback
from app.core.adk.models import build_vertex_client
from app.core.adk.snapshot import load_turn_snapshot
from app.core.adk.telemetry import adk_trace_context
from app.core.adk.types import (
    HistorySummary,
    InlineFeedbackEntry,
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
from app.models.agent_llm_config import AgentType
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import SimulationSessionRepository

ADK_APP_NAME = "rehearsed_classroom"
_INLINE_FEEDBACK_WAIT_SECONDS = 12.0
_INPUT_BLOCKED_MESSAGE = "I cannot process that message due to safety policy."


@dataclass(slots=True)
class _TurnAccumulator:
    """Mutable per-turn telemetry and streamed text buffer."""

    turn_start: float
    student_start: float | None = None
    guardrail_ms: float | None = None
    student_ttft_ms: float | None = None
    stt_ms: float | None = None
    chunks: list[str] = field(default_factory=list)
    final_text: str = ""
    blocked: bool = False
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


def _build_user_content(request: TurnRequest) -> types.Content:
    """Construct the multimodal GenAI ``Content`` for a teacher turn."""
    parts: list[types.Part] = []
    if request.teacher_text:
        parts.append(types.Part(text=request.teacher_text))
    if request.whiteboard and request.whiteboard.image_bytes:
        parts.append(types.Part.from_bytes(data=request.whiteboard.image_bytes, mime_type="image/png"))
    if request.whiteboard and request.whiteboard.narrated_board:
        parts.append(types.Part(text=f"[Whiteboard] {request.whiteboard.narrated_board}"))
    if not parts:
        parts.append(types.Part(text=""))
    return types.Content(role="user", parts=parts)


def _build_model_armor_plugins(
    *,
    client: ModelArmorAsyncClient | None,
    response_template_name: str | None = None,
) -> list[BasePlugin]:
    """Instantiate ``ModelArmorPlugin`` for response screening when configured.

    Prompt screening runs explicitly *before* ``Runner.run_async`` so blocked
    prompts never reach the LLM router or pollute ``adk.events``.
    """
    if not response_template_name or client is None:
        return []
    config = ModelArmorConfig(
        response_template_name=response_template_name,
        block_on_screening_failure=True,
    )
    return [ModelArmorPlugin(config=config, client=client)]


def _build_student_response_event(
    *,
    turn_id: str,
    student: StudentProfile,
    reply_text: str,
    acc: _TurnAccumulator,
    router_ms: float,
    used_fast_path: bool,
) -> TurnStreamEvent:
    """Build the ``student_response`` SSE event with separated latency and token telemetry."""
    base_start = acc.student_start if acc.student_start is not None else acc.turn_start
    total_ms = round((time.perf_counter() - base_start) * 1000.0, 2)
    telemetry: dict[str, Any] = {
        "router_ms": router_ms,
        "used_fast_path": used_fast_path,
        "student_ttft_ms": acc.student_ttft_ms if acc.student_ttft_ms is not None else total_ms,
        "student_total_ms": total_ms,
        "prompt_tokens": acc.prompt_tokens,
        "completion_tokens": acc.completion_tokens,
        "thoughts_tokens": acc.thoughts_tokens,
        "cached_tokens": acc.cached_tokens,
    }
    if acc.guardrail_ms is not None:
        telemetry["guardrail_ms"] = acc.guardrail_ms
    if acc.stt_ms is not None:
        telemetry["stt_ms"] = acc.stt_ms
    return TurnStreamEvent(
        type=TurnStreamEventType.STUDENT_RESPONSE,
        turn_id=turn_id,
        payload={
            "student_id": student.id,
            "student_name": student.name,
            "display_text_color": student.display_text_color,
            "voice_name": student.voice_name,
            "text": reply_text,
            "telemetry": telemetry,
        },
    )


@dataclass(frozen=True, slots=True)
class ADKOrchestratorDeps:
    """Injected boundary dependencies for ``ADKClassroomOrchestrator``."""

    database_service: DatabaseService
    session_service: BaseSessionService
    genai_client: genai.Client | None = None
    model_armor_template: str | None = None
    model_armor_client: ModelArmorAsyncClient | None = None
    task_registry: BackgroundTaskRegistry = background_task_registry
    model_factory: GeminiModelFactory = _default_model_factory


class ADKClassroomOrchestrator:
    """Stateless ADK classroom engine satisfying ``ClassroomOrchestrator``."""

    def __init__(self, deps: ADKOrchestratorDeps) -> None:
        """Initialize the orchestrator with injected DB, ADK session, and model clients."""
        self._db = deps.database_service
        self._session_service = deps.session_service
        self._genai_client = deps.genai_client
        self._model_armor_template = (
            deps.model_armor_template if deps.model_armor_template is not None else settings.MODEL_ARMOR_TEMPLATE
        )
        self._model_armor_client = deps.model_armor_client
        self._task_registry = deps.task_registry
        self._model_factory = deps.model_factory

    def _client(self) -> genai.Client:
        """Return the injected ``genai.Client`` or construct a default Vertex client."""
        if self._genai_client is not None:
            return self._genai_client
        return build_vertex_client()

    async def _screen_teacher_prompt(self, teacher_text: str, acc: _TurnAccumulator) -> str | None:
        """Screen teacher input via Model Armor *before* ADK routing or session event append."""
        if not self._model_armor_template or self._model_armor_client is None or not teacher_text.strip():
            return None
        start = time.perf_counter()
        request = SanitizeUserPromptRequest(
            name=self._model_armor_template,
            user_prompt_data=modelarmor_types.DataItem(text=teacher_text),
        )
        response = await self._model_armor_client.sanitize_user_prompt(request=request)
        acc.guardrail_ms = round((time.perf_counter() - start) * 1000.0, 2)
        result = response.sanitization_result
        if result.filter_match_state == FilterMatchState.MATCH_FOUND:
            logger.warning("model_armor_prompt_blocked", guardrail_ms=acc.guardrail_ms)
            return _INPUT_BLOCKED_MESSAGE
        if result.invocation_result != InvocationResult.SUCCESS:
            logger.error("model_armor_screening_failed", invocation_result=str(result.invocation_result))
            return _INPUT_BLOCKED_MESSAGE
        return None

    async def _ensure_session(self, run_id: str, user_id: int) -> Session:
        """Ensure an ADK session exists for ``(user_id, run_id)`` and return it."""
        existing = await self._session_service.get_session(
            app_name=ADK_APP_NAME,
            user_id=str(user_id),
            session_id=run_id,
        )
        if existing is not None:
            return existing
        return await self._session_service.create_session(
            app_name=ADK_APP_NAME,
            user_id=str(user_id),
            session_id=run_id,
        )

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

    def _build_runner(
        self,
        snapshot: ScenarioTurnSnapshot,
        request: TurnRequest,
        client: genai.Client,
    ) -> tuple[ClassroomTurnAgent, Runner]:
        """Assemble the ADK ``App`` (plugins + explicit compaction summarizer) and ``Runner``."""
        turn_agent = ClassroomTurnAgent(
            name="classroom_turn_agent",
            snapshot=snapshot,
            turn_id=request.turn_id,
            target_agent_id=request.target_agent_id,
            genai_client=client,
            model_factory=self._model_factory,
        )
        plugins = _build_model_armor_plugins(client=self._model_armor_client)
        summary_cfg = resolve_agent_config(snapshot.agent_configs, AgentType.STUDENT_AGENT)
        summarizer = LlmEventSummarizer(llm=self._model_factory(summary_cfg.model_name, client))
        compaction = EventsCompactionConfig(
            compaction_interval=settings.ADK_COMPACTION_INTERVAL,
            overlap_size=settings.ADK_COMPACTION_OVERLAP,
            summarizer=summarizer,
        )
        app = App(name=ADK_APP_NAME, root_agent=turn_agent, plugins=plugins, events_compaction_config=compaction)
        return turn_agent, Runner(app=app, session_service=self._session_service)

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
        """Start disconnect-safe inline feedback generation when enabled on the scenario."""
        if not snapshot.in_the_moment_feedback_enabled or snapshot.inline_feedback_config is None:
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
        )
        return self._task_registry.spawn(
            generate_and_persist_inline_feedback(feedback_request, client=client, database_service=self._db),
            name=f"inline_feedback:{request.run_id}:{request.turn_id}",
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
        """Process one ADK event into an optional SSE event and update telemetry."""
        acc.record_usage(event)
        if event.custom_metadata and event.custom_metadata.get("model_armor_blocked"):
            acc.blocked = True
            return TurnStreamEvent(
                type=TurnStreamEventType.GUARDRAIL_BLOCKED,
                turn_id=turn_id,
                payload={"message": _event_text(event) or "Response blocked by safety policy."},
            )
        text = _event_text(event)
        if not text:
            return None
        if not event.partial:
            acc.final_text = text
            return None
        if acc.student_ttft_ms is None:
            base_start = acc.student_start if acc.student_start is not None else acc.turn_start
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

    async def _run_model_stream(
        self,
        *,
        runner: Runner,
        turn_agent: ClassroomTurnAgent,
        request: TurnRequest,
        snapshot: ScenarioTurnSnapshot,
        acc: _TurnAccumulator,
    ) -> AsyncIterator[TurnStreamEvent]:
        """Consume ADK events, halting immediately on Model Armor block."""
        acc.student_start = time.perf_counter()
        async for event in runner.run_async(
            user_id=str(request.user_id),
            session_id=request.run_id,
            new_message=_build_user_content(request),
            run_config=RunConfig(streaming_mode=StreamingMode.SSE),
        ):
            selected = turn_agent.last_routing.selected_student if turn_agent.last_routing else None
            stream_event = self._handle_model_event(
                event=event,
                turn_id=request.turn_id,
                whiteboard_enabled=snapshot.whiteboard_enabled,
                acc=acc,
                selected_student=selected,
            )
            if stream_event is None:
                continue
            yield stream_event
            if stream_event.type == TurnStreamEventType.GUARDRAIL_BLOCKED:
                return

    def _trace_metadata(self, snapshot: ScenarioTurnSnapshot, turn_id: str) -> dict[str, str]:
        """Build IRB-safe trace metadata dict for a classroom turn."""
        return {
            "app_version": snapshot.app_version,
            "prompt_template_version": snapshot.prompt_template_version,
            "scenario_name": snapshot.scenario_name,
            "turn_id": turn_id,
        }

    def _blocked_turn_events(self, turn_id: str, message: str, guardrail_ms: float | None) -> list[TurnStreamEvent]:
        """Build terminal ``guardrail_blocked`` + ``done`` SSE events."""
        return [
            TurnStreamEvent(
                type=TurnStreamEventType.GUARDRAIL_BLOCKED,
                turn_id=turn_id,
                payload={"message": message, "guardrail_ms": guardrail_ms},
            ),
            TurnStreamEvent(type=TurnStreamEventType.DONE, turn_id=turn_id, payload={"status": "blocked"}),
        ]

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
        """Resolve audio ingress (if any) and screen the prompt before student routing."""
        events: list[TurnStreamEvent] = []
        effective_request = request
        if request.teacher_audio:
            session = await self._ensure_session(request.run_id, request.user_id)
            effective_request, transcribed_event = await self._resolve_audio_ingress(
                request, snapshot, client, extract_recent_history(session.events), acc
            )
            if transcribed_event is not None:
                events.append(transcribed_event)
                if not (effective_request.teacher_text or "").strip():
                    events.extend(self._empty_transcript_events(effective_request.turn_id))
                    return effective_request, events, True
        blocked_msg = await self._screen_teacher_prompt(effective_request.teacher_text or "", acc)
        if blocked_msg is not None:
            events.extend(self._blocked_turn_events(effective_request.turn_id, blocked_msg, acc.guardrail_ms))
            return effective_request, events, True
        return effective_request, events, False

    async def stream_turn(self, request: TurnRequest) -> AsyncIterator[TurnStreamEvent]:
        """Execute a classroom text or audio turn via ADK and yield typed SSE streaming events."""
        acc = _TurnAccumulator(turn_start=time.perf_counter())
        snapshot = await load_turn_snapshot(self._db, request)
        client = self._client()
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
            if not request.teacher_audio:
                await self._ensure_session(effective_request.run_id, effective_request.user_id)
            turn_agent, runner = self._build_runner(snapshot, effective_request, client)
            async for stream_event in self._run_model_stream(
                runner=runner, turn_agent=turn_agent, request=effective_request, snapshot=snapshot, acc=acc
            ):
                yield stream_event
                if stream_event.type == TurnStreamEventType.GUARDRAIL_BLOCKED:
                    yield TurnStreamEvent(
                        type=TurnStreamEventType.DONE, turn_id=effective_request.turn_id, payload={"status": "blocked"}
                    )
                    return
            routing = turn_agent.last_routing
            selected_student = routing.selected_student if routing is not None else snapshot.students[0]
            reply_text = acc.final_text or "".join(acc.chunks)
            # Spawn inline feedback BEFORE yielding student_response so it runs in parallel with TTS.
            feedback_task = self._spawn_inline_feedback(
                snapshot=snapshot,
                request=effective_request,
                selected_student=selected_student,
                reply_text=reply_text,
                recent_history=turn_agent.last_history,
                client=client,
            )
        yield _build_student_response_event(
            turn_id=effective_request.turn_id,
            student=selected_student,
            reply_text=reply_text,
            acc=acc,
            router_ms=routing.router_ms if routing is not None else 0.0,
            used_fast_path=routing.used_fast_path if routing is not None else False,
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
                text = _event_text(event)
                if text:
                    messages.append(
                        SessionMessageEntry(
                            author=event.author,
                            text=text,
                            metadata=dict(event.custom_metadata or {}),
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
        """Delete the stored ADK session for ``run_id`` if it exists."""
        existing = await self._session_service.get_session(
            app_name=ADK_APP_NAME,
            user_id=str(user_id),
            session_id=run_id,
        )
        if existing is not None:
            await self._session_service.delete_session(
                app_name=ADK_APP_NAME,
                user_id=str(user_id),
                session_id=run_id,
            )
            logger.info("adk_session_cleared", run_id=run_id, user_id=user_id)
