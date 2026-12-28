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
from google.adk.events import Event
from google.adk.integrations.model_armor import ModelArmorConfig, ModelArmorPlugin
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService
from google.cloud.modelarmor_v1 import ModelArmorAsyncClient
from google.genai import types

from app.core.adk.classroom_agent import ClassroomTurnAgent, GeminiModelFactory, _default_model_factory
from app.core.adk.inline_feedback import InlineFeedbackRequest, generate_and_persist_inline_feedback
from app.core.adk.models import build_vertex_client
from app.core.adk.telemetry import adk_trace_context
from app.core.adk.types import (
    AgentRuntimeConfig,
    HistorySummary,
    InlineFeedbackConfig,
    ScenarioTurnSnapshot,
    StudentProfile,
)
from app.core.adk.voice_ingress import VoiceIngressRequest, transcribe_and_route_audio
from app.core.config import compute_research_subject_id, settings
from app.core.domain import TurnRequest, TurnStreamEvent
from app.core.logging import logger
from app.core.tasks import BackgroundTaskRegistry, background_task_registry
from app.core.whiteboard.engine import (
    check_pedagogical_alignment,
    extract_fallback_dialogue,
    validate_student_whiteboard_output,
)
from app.core.whiteboard.schemas import build_turn_response_schema
from app.models.agent_llm_config import AgentType, ThinkingLevel
from app.models.feedback import FeedbackType
from app.services.database.base import DatabaseService

ADK_APP_NAME = "rehearsed_classroom"
_INLINE_FEEDBACK_WAIT_SECONDS = 12.0


@dataclass(slots=True)
class _TurnAccumulator:
    """Mutable per-turn telemetry and streamed text buffer."""

    turn_start: float
    student_ttft_ms: float | None = None
    stt_ms: float = 0.0
    chunks: list[str] = field(default_factory=list)
    final_text: str = ""
    blocked: bool = False
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0

    def record_usage(self, event: Event) -> None:
        """Capture token usage counters from an ADK event when present."""
        usage = event.usage_metadata
        if usage is None:
            return
        self.prompt_tokens = getattr(usage, "prompt_token_count", None) or self.prompt_tokens
        self.completion_tokens = getattr(usage, "candidates_token_count", None) or self.completion_tokens
        self.cached_tokens = getattr(usage, "cached_content_token_count", None) or self.cached_tokens


def _event_text(event: Event) -> str:
    """Extract concatenated text from an ADK event's content parts."""
    if event.content is None or not event.content.parts:
        return ""
    return "".join(part.text for part in event.content.parts if part.text)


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
            entries.append({"author": event.author, "text": text, "metadata": metadata})
    return entries


def _build_user_content(request: TurnRequest) -> types.Content:
    """Construct the multimodal GenAI ``Content`` for a teacher turn.

    Attaches snapshot image bytes ONLY when ``freehand_changed`` is True so
    structured-only turns stay at zero vision tokens via ``BoardNarrator``.
    """
    parts: list[types.Part] = []
    if request.teacher_text:
        parts.append(types.Part(text=request.teacher_text))
    wb = request.whiteboard
    if wb is not None and wb.freehand_changed and wb.image_bytes:
        parts.append(
            types.Part.from_bytes(
                data=wb.image_bytes,
                mime_type=wb.image_mime_type or "image/webp",
            )
        )
    if wb is not None and wb.narrated_board:
        parts.append(types.Part(text=f"[Whiteboard] {wb.narrated_board}"))
    if not parts:
        parts.append(types.Part(text=""))
    return types.Content(role="user", parts=parts)


def _build_model_armor_plugins(
    *,
    template_name: str,
    client: ModelArmorAsyncClient | None,
    response_template_name: str | None = None,
) -> list[BasePlugin]:
    """Instantiate ``ModelArmorPlugin`` for prompt screening (and optional response screening)."""
    if not template_name:
        return []
    config = ModelArmorConfig(
        prompt_template_name=template_name,
        response_template_name=response_template_name or None,
        block_on_screening_failure=True,
    )
    return [ModelArmorPlugin(config=config, client=client)]


def _map_student_profile(agent: Any) -> StudentProfile:
    """Convert an ORM ``Agent`` row into an immutable ``StudentProfile``."""
    personality_desc = agent.agent_personality.personality_description if agent.agent_personality else ""
    voice_name = agent.voice.voice_name if agent.voice else ""
    return StudentProfile(
        id=agent.id,
        name=agent.name,
        objective=agent.objective,
        instructions=agent.instructions,
        constraints=agent.constraints,
        context=agent.context,
        personality_description=personality_desc,
        voice_name=voice_name,
        display_text_color=agent.display_text_color,
    )


def _map_inline_feedback(row: Any | None) -> InlineFeedbackConfig | None:
    """Convert an optional ORM ``Feedback`` row into an ``InlineFeedbackConfig``."""
    if row is None:
        return None
    return InlineFeedbackConfig(
        objective=row.objective,
        instructions=row.instructions,
        constraints=row.constraints,
        context=row.context,
        output_format=row.output_format or "",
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
    routing_meta: tuple[float, bool] = (0.0, False),
    whiteboard_meta: _WhiteboardTurnMeta | None = None,
) -> TurnStreamEvent:
    """Build the terminal ``student_response`` SSE event with latency and token telemetry."""
    router_ms, used_fast_path = routing_meta
    total_ms = round((time.perf_counter() - acc.turn_start) * 1000.0, 2)
    telemetry: dict[str, Any] = {
        "router_ms": router_ms,
        "used_fast_path": used_fast_path,
        "student_ttft_ms": acc.student_ttft_ms if acc.student_ttft_ms is not None else total_ms,
        "student_total_ms": total_ms,
        "prompt_tokens": acc.prompt_tokens,
        "completion_tokens": acc.completion_tokens,
        "cached_tokens": acc.cached_tokens,
    }
    if acc.stt_ms > 0.0:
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
    return TurnStreamEvent(type="student_response", turn_id=turn_id, payload=payload)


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

    async def _load_turn_snapshot(self, request: TurnRequest) -> ScenarioTurnSnapshot:
        """Execute short Tx 1 read loading scenario, students, inline feedback, and LLM configs."""
        async with self._db.unit_of_work() as uow:
            scenario = await uow.scenarios.get_scenario(request.scenario_id)
            if scenario is None:
                raise ValueError(f"Scenario {request.scenario_id} not found")
            agents = await uow.agents.get_agents_by_scenario(request.scenario_id)
            inline_feedback_row = await uow.feedback.get_feedback_by_type(FeedbackType.INLINE, request.scenario_id)
            raw_configs = await uow.agent_llm_config.get_all_configs_with_models()
            run = await uow.simulation_sessions.get_run(request.run_id)

        students = tuple(_map_student_profile(agent) for agent in agents)
        if not students:
            raise ValueError(f"Scenario {request.scenario_id} has no student agents configured")
        agent_configs = {
            role: AgentRuntimeConfig(
                model_name=cfg["model_name"],
                thinking_level=ThinkingLevel(cfg["thinking_level"]),
            )
            for role, cfg in raw_configs.items()
        }
        subject_id = run.research_subject_id if run is not None else compute_research_subject_id(request.user_id)
        return ScenarioTurnSnapshot(
            scenario_id=request.scenario_id,
            scenario_name=scenario.name,
            whiteboard_enabled=scenario.whiteboard_enabled,
            in_the_moment_feedback_enabled=scenario.in_the_moment_feedback_enabled,
            students=students,
            agent_configs=agent_configs,
            research_subject_id=subject_id,
            app_version=run.app_version if run is not None else settings.APP_VERSION,
            prompt_template_version=(
                run.prompt_template_version if run is not None else settings.PROMPT_TEMPLATE_VERSION
            ),
            representation_rules=scenario.representation_rules or "",
            inline_feedback_config=_map_inline_feedback(inline_feedback_row),
        )

    async def _ensure_session(self, run_id: str, user_id: int) -> None:
        """Ensure an ADK session exists for ``(user_id, run_id)``."""
        existing = await self._session_service.get_session(
            app_name=ADK_APP_NAME,
            user_id=str(user_id),
            session_id=run_id,
        )
        if existing is None:
            await self._session_service.create_session(
                app_name=ADK_APP_NAME,
                user_id=str(user_id),
                session_id=run_id,
            )

    def _build_runner(
        self,
        snapshot: ScenarioTurnSnapshot,
        request: TurnRequest,
        client: genai.Client,
    ) -> tuple[ClassroomTurnAgent, Runner]:
        """Assemble the ADK ``App`` (plugins + compaction) and ``Runner`` for one turn."""
        active_ids = tuple(
            str(el["id"]) for el in (request.whiteboard.current_elements if request.whiteboard else []) if el.get("id")
        )
        turn_agent = ClassroomTurnAgent(
            name="classroom_turn_agent",
            snapshot=snapshot,
            turn_id=request.turn_id,
            target_agent_id=request.target_agent_id,
            active_element_ids=active_ids,
            genai_client=client,
            model_factory=self._model_factory,
        )
        plugins = _build_model_armor_plugins(
            template_name=self._model_armor_template,
            client=self._model_armor_client,
        )
        compaction = EventsCompactionConfig(
            compaction_interval=settings.ADK_COMPACTION_INTERVAL,
            overlap_size=settings.ADK_COMPACTION_OVERLAP,
        )
        app = App(
            name=ADK_APP_NAME,
            root_agent=turn_agent,
            plugins=plugins,
            events_compaction_config=compaction,
        )
        runner = Runner(app=app, session_service=self._session_service)
        return turn_agent, runner

    async def _await_inline_feedback(
        self,
        task: asyncio.Task[list[str] | None],
        turn_id: str,
    ) -> TurnStreamEvent:
        """Await the disconnect-safe inline feedback task and convert to an SSE event."""
        try:
            items = await asyncio.wait_for(asyncio.shield(task), timeout=_INLINE_FEEDBACK_WAIT_SECONDS)
        except TimeoutError:
            return TurnStreamEvent(
                type="warning",
                turn_id=turn_id,
                payload={"code": "inline_feedback_timeout", "message": "Inline feedback is still processing."},
            )
        if items is None:
            return TurnStreamEvent(
                type="warning",
                turn_id=turn_id,
                payload={"code": "inline_feedback_unavailable", "message": "Inline feedback could not be generated."},
            )
        return TurnStreamEvent(type="inline_feedback", turn_id=turn_id, payload={"items": items})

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
        cfg = snapshot.agent_configs.get(AgentType.INLINE_FEEDBACK.value)
        model_name = cfg.model_name if cfg is not None else settings.LLM_MODEL
        thinking_level = cfg.thinking_level if cfg is not None else ThinkingLevel.LOW
        feedback_request = InlineFeedbackRequest(
            session_id=request.run_id,
            turn_id=request.turn_id,
            model_name=model_name,
            thinking_level=thinking_level,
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
                type="guardrail_blocked",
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
            acc.student_ttft_ms = round((time.perf_counter() - acc.turn_start) * 1000.0, 2)
        acc.chunks.append(text)
        if whiteboard_enabled:
            return None
        payload: dict[str, Any] = {"delta": text}
        if selected_student is not None:
            payload["student_id"] = selected_student.id
            payload["voice_name"] = selected_student.voice_name
        return TurnStreamEvent(type="student_text_delta", turn_id=turn_id, payload=payload)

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
        user_content = _build_user_content(request)
        run_config = RunConfig(streaming_mode=StreamingMode.SSE)
        async for event in runner.run_async(
            user_id=str(request.user_id),
            session_id=request.run_id,
            new_message=user_content,
            run_config=run_config,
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
            if stream_event.type == "guardrail_blocked":
                return

    async def _resolve_audio_ingress(
        self,
        request: TurnRequest,
        snapshot: ScenarioTurnSnapshot,
        client: genai.Client,
        acc: _TurnAccumulator,
    ) -> tuple[TurnRequest, TurnStreamEvent | None]:
        """Transcribe and optionally route an audio turn before ADK execution."""
        if not request.teacher_audio or (request.teacher_text and request.teacher_text.strip()):
            return request, None

        role_cfg = snapshot.agent_configs.get(AgentType.VOICE_INGRESS.value)
        model_name = role_cfg.model_name if role_cfg is not None else settings.LLM_MODEL
        thinking_level = role_cfg.thinking_level if role_cfg is not None else ThinkingLevel.MINIMAL
        ingress = await transcribe_and_route_audio(
            VoiceIngressRequest(
                audio_bytes=request.teacher_audio,
                mime_type=request.teacher_audio_mime_type,
                model_name=model_name,
                thinking_level=thinking_level,
                students=snapshot.students,
            ),
            client=client,
        )
        acc.stt_ms = ingress.stt_ms
        effective_request = TurnRequest(
            run_id=request.run_id,
            user_id=request.user_id,
            scenario_id=request.scenario_id,
            turn_id=request.turn_id,
            teacher_text=ingress.utterance_text,
            teacher_audio=None,
            target_agent_id=request.target_agent_id or ingress.target_student_id,
            whiteboard=request.whiteboard,
        )
        event = TurnStreamEvent(
            type="utterance_transcribed",
            turn_id=request.turn_id,
            payload={
                "text": ingress.utterance_text,
                "target_student_id": ingress.target_student_id,
                "stt_ms": ingress.stt_ms,
            },
        )
        return effective_request, event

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
        """Execute a classroom turn via ADK and yield typed SSE streaming events."""
        acc = _TurnAccumulator(turn_start=time.perf_counter())
        snapshot = await self._load_turn_snapshot(request)
        await self._ensure_session(request.run_id, request.user_id)
        client = self._client()
        effective_request, transcribed_event = await self._resolve_audio_ingress(request, snapshot, client, acc)
        if transcribed_event is not None:
            yield transcribed_event
        turn_agent, runner = self._build_runner(snapshot, effective_request, client)

        trace_metadata = {
            "app_version": snapshot.app_version,
            "prompt_template_version": snapshot.prompt_template_version,
            "scenario_name": snapshot.scenario_name,
            "turn_id": effective_request.turn_id,
        }
        with adk_trace_context(
            run_id=effective_request.run_id,
            research_subject_id=snapshot.research_subject_id,
            metadata=trace_metadata,
        ):
            async for stream_event in self._run_model_stream(
                runner=runner,
                turn_agent=turn_agent,
                request=effective_request,
                snapshot=snapshot,
                acc=acc,
            ):
                yield stream_event
                if stream_event.type == "guardrail_blocked":
                    yield TurnStreamEvent(
                        type="done",
                        turn_id=effective_request.turn_id,
                        payload={"status": "blocked"},
                    )
                    return

        routing = turn_agent.last_routing
        selected_student = routing.selected_student if routing is not None else snapshot.students[0]
        raw_reply_text = acc.final_text or "".join(acc.chunks)
        reply_text, whiteboard_meta = await self._finalize_whiteboard_reply(
            raw_reply=raw_reply_text,
            request=effective_request,
            snapshot=snapshot,
            client=client,
        )
        yield _build_student_response_event(
            turn_id=effective_request.turn_id,
            student=selected_student,
            reply_text=reply_text,
            acc=acc,
            routing_meta=(
                routing.router_ms if routing is not None else 0.0,
                routing.used_fast_path if routing is not None else False,
            ),
            whiteboard_meta=whiteboard_meta,
        )

        feedback_task = self._spawn_inline_feedback(
            snapshot=snapshot,
            request=effective_request,
            selected_student=selected_student,
            reply_text=reply_text,
            recent_history=turn_agent.last_history,
            client=client,
        )
        if feedback_task is not None:
            yield await self._await_inline_feedback(feedback_task, effective_request.turn_id)

        yield TurnStreamEvent(type="done", turn_id=effective_request.turn_id, payload={"status": "completed"})

    async def get_session_snapshot(self, run_id: str, user_id: int) -> dict[str, Any]:
        """Return ADK conversation events plus persisted ``public.inline_feedback`` records."""
        session = await self._session_service.get_session(
            app_name=ADK_APP_NAME,
            user_id=str(user_id),
            session_id=run_id,
        )
        messages: list[dict[str, Any]] = []
        if session is not None:
            for event in session.events:
                messages.extend(_extract_event_messages(event))
        async with self._db.unit_of_work() as uow:
            feedback_rows = await uow.simulation_sessions.list_inline_feedback(run_id)
        return {
            "run_id": run_id,
            "messages": messages,
            "inline_feedback": [
                {
                    "turn_id": row.turn_id,
                    "status": str(row.status),
                    "items": list(row.feedback_items),
                }
                for row in feedback_rows
            ],
        }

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
