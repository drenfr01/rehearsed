"""Google ADK Live orchestration for 1-on-1 bidirectional voice conversations."""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from google import genai
from google.adk.agents import LiveRequestQueue, LlmAgent
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.apps.app import App
from google.adk.events import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService
from google.genai import types

from app.core.adk.live_whiteboard import LiveWhiteboardToolDeps, build_live_whiteboard_tools
from app.core.adk.models import ConfiguredGemini, build_thinking_config, resolve_live_backend
from app.core.adk.orchestrator import ADK_APP_NAME
from app.core.adk.telemetry import adk_trace_context
from app.core.config import GeminiLiveBackend, settings
from app.core.logging import logger
from app.core.whiteboard.sketch_compiler import WhiteboardSketchCompiler
from app.models.agent_llm_config import ThinkingLevel, supports_live_thinking_level
from app.services.database.base import DatabaseService
from app.services.voice_design import is_custom_voice_id

_NON_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]+")
_LIVE_STREAM_END = object()
DEFAULT_LIVE_FALLBACK_VOICE = "Aoede"
LiveModelFactory = Callable[..., BaseLlm]


@dataclass(frozen=True, slots=True)
class LiveSessionSpec:
    """Immutable metadata and prompt bundle for a single 1-on-1 Live session."""

    run_id: str
    user_id: int
    research_subject_id: str
    scenario_id: int
    scenario_name: str
    agent_id: str
    agent_name: str
    system_prompt: str
    voice_name: str
    initial_prompt: str
    resumption_handle: str | None = None
    model_name: str | None = None
    thinking_level: ThinkingLevel = ThinkingLevel.MINIMAL
    whiteboard_enabled: bool = False
    representation_rules: str = ""


@dataclass(frozen=True, slots=True)
class LiveOutboundFrame:
    """Single WebSocket frame translated from an ADK Live ``Event``."""

    audio_bytes: bytes | None = None
    json_payload: dict[str, Any] | None = None
    resumption_handle: str | None = None
    is_conversation_activity: bool = False


def safe_agent_name(raw_name: str) -> str:
    """Sanitize a student display name into a valid ADK agent identifier."""
    cleaned = _NON_IDENT_RE.sub("_", raw_name.strip()).strip("_").lower()
    if not cleaned:
        return "student_live_agent"
    if cleaned[0].isdigit():
        return f"student_{cleaned}"
    return cleaned


def _resolve_live_thinking_level(spec: LiveSessionSpec) -> ThinkingLevel:
    """Floor thinking level to ``LOW`` when whiteboard tools are enabled."""
    if spec.whiteboard_enabled and spec.thinking_level == ThinkingLevel.MINIMAL:
        return ThinkingLevel.LOW
    return spec.thinking_level


def _build_default_model_factory(
    live_client: genai.Client | None,
    live_clients: Mapping[GeminiLiveBackend, genai.Client] | None = None,
) -> LiveModelFactory:
    """Return a model factory selecting the lifespan-shared ``genai.Client`` per model backend."""

    def _factory(model_name: str | None = None) -> BaseLlm:
        resolved_model = model_name or settings.GEMINI_LIVE_MODEL
        backend = resolve_live_backend(resolved_model)
        if live_clients is not None:
            return ConfiguredGemini.for_live(
                model=resolved_model,
                client=live_clients.get(backend),
                backend=backend,
            )
        return ConfiguredGemini.for_live(model=resolved_model, client=live_client, backend=backend)

    return _factory


def build_live_run_config(
    voice_name: str,
    *,
    is_vertexai: bool,
    resumption_handle: str | None = None,
) -> RunConfig:
    """Build an ADK ``RunConfig`` tuned for low-latency BIDI voice with VAD and resumption."""
    resolved_voice = (
        DEFAULT_LIVE_FALLBACK_VOICE if not voice_name.strip() or is_custom_voice_id(voice_name) else voice_name.strip()
    )
    return RunConfig(
        streaming_mode=StreamingMode.BIDI,
        response_modalities=[types.Modality.AUDIO],
        speech_config=types.SpeechConfig(
            language_code=settings.GEMINI_LIVE_LANGUAGE_CODE,
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=resolved_voice),
            ),
        ),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                disabled=False,
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                silence_duration_ms=settings.GEMINI_LIVE_VAD_SILENCE_MS,
            )
        ),
        context_window_compression=types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow(),
        ),
        # Transparent resumption is supported on Vertex AI only; ADK raises on AI Studio.
        session_resumption=types.SessionResumptionConfig(
            handle=resumption_handle,
            transparent=True if is_vertexai else None,
        ),
    )


def _extract_content_frames(event: Event, *, has_output_tx: bool) -> list[LiveOutboundFrame]:
    """Translate inline PCM audio and fallback text parts from an ADK event."""
    if event.content is None or not event.content.parts:
        return []
    frames: list[LiveOutboundFrame] = []
    is_final = not bool(event.partial)
    for part in event.content.parts:
        inline_data = part.inline_data
        if inline_data is not None and inline_data.data:
            frames.append(LiveOutboundFrame(audio_bytes=inline_data.data, is_conversation_activity=True))
        if not has_output_tx and part.text and not getattr(part, "thought", False):
            frames.append(
                LiveOutboundFrame(
                    json_payload={"type": "transcript_agent", "text": part.text, "is_final": is_final},
                    is_conversation_activity=True,
                )
            )
    return frames


def _extract_transcription_frames(event: Event) -> list[LiveOutboundFrame]:
    """Translate input and output audio transcription events preserving ``is_final``."""
    frames: list[LiveOutboundFrame] = []
    input_tx = event.input_transcription
    if input_tx and input_tx.text:
        frames.append(
            LiveOutboundFrame(
                json_payload={
                    "type": "transcript_user",
                    "text": input_tx.text,
                    "is_final": bool(input_tx.finished),
                },
                is_conversation_activity=True,
            )
        )
    output_tx = event.output_transcription
    if output_tx and output_tx.text:
        frames.append(
            LiveOutboundFrame(
                json_payload={
                    "type": "transcript_agent",
                    "text": output_tx.text,
                    "is_final": bool(output_tx.finished),
                },
                is_conversation_activity=True,
            )
        )
    return frames


def _extract_control_frames(event: Event) -> list[LiveOutboundFrame]:
    """Translate transcription, barge-in, turn-complete, resumption, VAD, and error metadata."""
    frames = _extract_transcription_frames(event)
    if event.interrupted:
        frames.append(LiveOutboundFrame(json_payload={"type": "interrupted"}, is_conversation_activity=True))
    if event.turn_complete:
        frames.append(LiveOutboundFrame(json_payload={"type": "turn_complete"}, is_conversation_activity=True))
    if event.voice_activity is not None:
        frames.append(LiveOutboundFrame(is_conversation_activity=True))
    update = event.live_session_resumption_update
    if update is not None and update.new_handle:
        frames.append(
            LiveOutboundFrame(
                json_payload={"type": "resumption_update", "resumable": bool(update.resumable)},
                resumption_handle=update.new_handle,
            )
        )
    if event.error_message:
        frames.append(LiveOutboundFrame(json_payload={"type": "error", "message": event.error_message}))
    return frames


def translate_live_event(event: Event) -> list[LiveOutboundFrame]:
    """Convert one ADK ``Event`` from ``Runner.run_live`` into zero or more WS frames."""
    has_output_tx = bool(event.output_transcription and event.output_transcription.text)
    return [
        *_extract_content_frames(event, has_output_tx=has_output_tx),
        *_extract_control_frames(event),
    ]


class ADKLiveOrchestrator:
    """Runs 1-on-1 Gemini Live voice sessions via ADK ``Runner.run_live()``."""

    def __init__(
        self,
        *,
        session_service: BaseSessionService,
        database_service: DatabaseService | None = None,
        live_client: genai.Client | None = None,
        live_clients: Mapping[GeminiLiveBackend, genai.Client] | None = None,
        model_factory: LiveModelFactory | None = None,
        sketch_compiler: WhiteboardSketchCompiler | None = None,
    ) -> None:
        """Initialize the Live orchestrator with shared ADK session storage, DB, and GenAI client(s)."""
        self._session_service = session_service
        self._db = database_service
        self._model_factory = model_factory or _build_default_model_factory(live_client, live_clients)
        self._sketch_compiler = sketch_compiler

    async def _ensure_session(self, run_id: str, user_id: int) -> None:
        """Ensure an ADK session exists under ``ADK_APP_NAME`` so summary feedback reads it."""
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

    def _build_instruction(self, spec: LiveSessionSpec) -> str:
        """Append structured whiteboard tool rules when ``whiteboard_enabled`` is True."""
        if not spec.whiteboard_enabled:
            return spec.system_prompt
        extra = (
            "\n\n## Shared Whiteboard\n"
            "You have blocking whiteboard tools that immediately update the shared board:\n"
            "- Use `add_text_note(text, label)` for equations (like '12 ÷ 3 = 4'), expressions, or written notes—never `draw_equal_groups`.\n"
            "- Use `add_boxes(count, label_prefix)` for empty containers/tanks (e.g., 4 empty tanks -> `add_boxes(count=4, label_prefix='Tank')`), "
            "or `draw_equal_groups(group_count, items_per_group, label_prefix)` with `items_per_group=0` for empty groups.\n"
            "- Never represent N empty containers by drawing 1 group with N items inside it.\n"
            "- Use `draw_equal_groups(group_count, items_per_group, label_prefix)` in a single call for multiple equal groups (e.g., 3 tanks of 3 fish -> `group_count=3, items_per_group=3`).\n"
            "- Use `plot_linear_equation`, `add_array`, or `add_number_line` for lines, grids, and number lines.\n"
            "- Use `draw_sketch(intent, label)` for any custom freehand-style drawing not covered above "
            "(fraction bars/pies, tape diagrams, tally marks, number bonds, geometry/angles, base-ten blocks, "
            "open number-line jumps, or story drawings). Describe exact counts, shading, labels, and any "
            "intentional student mistakes clearly in `intent`.\n"
            "- Use `update_sketch(element_id, intent, label)` to revise an existing sketch card.\n"
            "- Use `update_whiteboard_element`, `annotate_whiteboard_element`, `erase_whiteboard_element`, or `clear_whiteboard` with exact `element_id` values from `[Whiteboard Update]` or prior tool responses.\n"
            "- Never claim you drew, updated, or erased something unless you actually called the tool and received `status: 'ok'`. If a tool returns `status: 'rejected'`, fix the arguments and retry."
        )
        if spec.representation_rules.strip():
            extra += f"\nRepresentation rules: {spec.representation_rules.strip()}"
        return spec.system_prompt + extra

    def _create_live_model(self, model_name: str) -> BaseLlm:
        """Invoke the configured model factory with ``model_name`` when accepted."""
        try:
            return self._model_factory(model_name)
        except TypeError:
            return self._model_factory()

    def _build_whiteboard_tools(
        self,
        spec: LiveSessionSpec,
        out_queue: asyncio.Queue[LiveOutboundFrame | object] | None,
    ) -> list[Any]:
        """Return the blocking whiteboard toolset when enabled and backed by DB + queue."""
        if not spec.whiteboard_enabled or self._db is None or out_queue is None:
            return []

        async def _emit_board_update(payload: dict[str, Any]) -> None:
            await out_queue.put(LiveOutboundFrame(json_payload=payload, is_conversation_activity=True))

        return build_live_whiteboard_tools(
            LiveWhiteboardToolDeps(
                run_id=spec.run_id,
                student_id=spec.agent_id,
                database_service=self._db,
                on_board_updated=_emit_board_update,
                sketch_compiler=self._sketch_compiler,
                representation_rules=spec.representation_rules,
            )
        )

    def _build_app(
        self,
        spec: LiveSessionSpec,
        out_queue: asyncio.Queue[LiveOutboundFrame | object] | None = None,
    ) -> tuple[App, bool]:
        """Build an ADK ``App`` wrapping the Live student agent and optional whiteboard tools."""
        resolved_model = spec.model_name or settings.GEMINI_LIVE_MODEL
        live_model = self._create_live_model(resolved_model)
        model_client = getattr(live_model, "client", None)
        is_vertexai = (
            bool(getattr(model_client, "vertexai", False))
            if model_client is not None
            else settings.GEMINI_LIVE_BACKEND == GeminiLiveBackend.VERTEXAI
        )
        effective_thinking = _resolve_live_thinking_level(spec)
        generate_content_config = (
            types.GenerateContentConfig(thinking_config=build_thinking_config(effective_thinking))
            if supports_live_thinking_level(resolved_model)
            else None
        )
        tools = self._build_whiteboard_tools(spec, out_queue)
        agent = LlmAgent(
            name=safe_agent_name(spec.agent_name),
            model=live_model,
            static_instruction=self._build_instruction(spec),
            tools=tools,
            generate_content_config=generate_content_config,
        )
        return App(name=ADK_APP_NAME, root_agent=agent), is_vertexai

    async def _pump_runner_events(
        self,
        runner: Runner,
        spec: LiveSessionSpec,
        queue: LiveRequestQueue,
        run_config: RunConfig,
        out_queue: asyncio.Queue[LiveOutboundFrame | object],
    ) -> None:
        """Forward ``Runner.run_live`` events into ``out_queue`` alongside tool updates."""
        try:
            async for event in runner.run_live(
                user_id=str(spec.user_id),
                session_id=spec.run_id,
                live_request_queue=queue,
                run_config=run_config,
            ):
                for frame in translate_live_event(event):
                    await out_queue.put(frame)
        finally:
            await out_queue.put(_LIVE_STREAM_END)

    async def _iter_runner_frames(
        self,
        runner: Runner,
        spec: LiveSessionSpec,
        queue: LiveRequestQueue,
        run_config: RunConfig,
        out_queue: asyncio.Queue[LiveOutboundFrame | object] | None,
    ) -> AsyncIterator[LiveOutboundFrame]:
        """Yield outbound frames directly or multiplexed with non-blocking tool updates."""
        if out_queue is None:
            async for event in runner.run_live(
                user_id=str(spec.user_id),
                session_id=spec.run_id,
                live_request_queue=queue,
                run_config=run_config,
            ):
                for frame in translate_live_event(event):
                    yield frame
            return

        pump_task = asyncio.create_task(self._pump_runner_events(runner, spec, queue, run_config, out_queue))
        try:
            while True:
                item = await out_queue.get()
                if item is _LIVE_STREAM_END:
                    await pump_task
                    return
                if isinstance(item, LiveOutboundFrame):
                    yield item
        finally:
            if not pump_task.done():
                pump_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pump_task

    async def open_live_stream(
        self,
        spec: LiveSessionSpec,
        queue: LiveRequestQueue,
    ) -> AsyncIterator[LiveOutboundFrame]:
        """Yield outbound WebSocket frames from an active ADK ``Runner.run_live`` stream."""
        await self._ensure_session(spec.run_id, spec.user_id)
        out_queue: asyncio.Queue[LiveOutboundFrame | object] | None = (
            asyncio.Queue() if spec.whiteboard_enabled and self._db is not None else None
        )
        app, is_vertexai = self._build_app(spec, out_queue)
        run_config = build_live_run_config(
            spec.voice_name,
            is_vertexai=is_vertexai,
            resumption_handle=spec.resumption_handle,
        )
        resolved_model = spec.model_name or settings.GEMINI_LIVE_MODEL
        effective_thinking = _resolve_live_thinking_level(spec)
        trace_meta = {
            "scenario_id": spec.scenario_id,
            "scenario_name": spec.scenario_name,
            "agent_id": spec.agent_id,
            "agent_name": spec.agent_name,
            "model": resolved_model,
            "thinking_level": effective_thinking.value,
            "live_backend": (GeminiLiveBackend.VERTEXAI.value if is_vertexai else GeminiLiveBackend.AI_STUDIO.value),
            "whiteboard_enabled": spec.whiteboard_enabled,
        }
        logger.info(
            "adk_live_session_started",
            run_id=spec.run_id,
            scenario_id=spec.scenario_id,
            agent_id=spec.agent_id,
            model=resolved_model,
            thinking_level=effective_thinking.value,
            resumed=bool(spec.resumption_handle),
            whiteboard_enabled=spec.whiteboard_enabled,
        )
        with adk_trace_context(
            run_id=spec.run_id,
            research_subject_id=spec.research_subject_id,
            metadata=trace_meta,
            trace_name="one_on_one_live",
        ):
            async with Runner(app=app, session_service=self._session_service) as runner:
                async for frame in self._iter_runner_frames(runner, spec, queue, run_config, out_queue):
                    yield frame
