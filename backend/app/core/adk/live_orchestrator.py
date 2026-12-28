"""Google ADK Live orchestration for 1-on-1 bidirectional voice conversations."""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from typing import Any

from google.adk.agents import LiveRequestQueue, LlmAgent
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.apps.app import App
from google.adk.events import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService
from google.cloud.modelarmor_v1 import ModelArmorAsyncClient
from google.genai import types

from app.core.adk.live_whiteboard import LiveWhiteboardToolDeps, build_live_whiteboard_tool
from app.core.adk.models import ConfiguredGemini
from app.core.adk.orchestrator import ADK_APP_NAME, _build_model_armor_plugins
from app.core.adk.telemetry import adk_trace_context
from app.core.config import GeminiLiveBackend, settings
from app.core.logging import logger
from app.services.database.base import DatabaseService

_NON_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]+")
_LIVE_STREAM_END = object()
LiveModelFactory = Callable[[], BaseLlm]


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
    whiteboard_enabled: bool = False
    representation_rules: str = ""


@dataclass(frozen=True, slots=True)
class LiveOutboundFrame:
    """Single WebSocket frame translated from an ADK Live ``Event``."""

    audio_bytes: bytes | None = None
    json_payload: dict[str, Any] | None = None
    resumption_handle: str | None = None
    token_count: int = 0


def _safe_agent_name(raw_name: str) -> str:
    """Sanitize a student display name into a valid ADK agent identifier."""
    cleaned = _NON_IDENT_RE.sub("_", raw_name.strip()).strip("_").lower()
    if not cleaned:
        return "student_live_agent"
    if cleaned[0].isdigit():
        return f"student_{cleaned}"
    return cleaned


def _default_live_model_factory() -> BaseLlm:
    """Build the default ``ConfiguredGemini`` model for 1-on-1 Live sessions."""
    return ConfiguredGemini.for_live()


def build_live_run_config(
    voice_name: str,
    *,
    is_vertexai: bool,
    resumption_handle: str | None = None,
) -> RunConfig:
    """Build an ADK ``RunConfig`` tuned for low-latency BIDI voice with VAD and resumption."""
    return RunConfig(
        streaming_mode=StreamingMode.BIDI,
        response_modalities=[types.Modality.AUDIO],
        speech_config=types.SpeechConfig(
            language_code=settings.GEMINI_LIVE_LANGUAGE_CODE,
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name),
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
    for part in event.content.parts:
        inline_data = part.inline_data
        if inline_data is not None and inline_data.data:
            frames.append(LiveOutboundFrame(audio_bytes=inline_data.data))
        if not has_output_tx and part.text and not getattr(part, "thought", False):
            frames.append(LiveOutboundFrame(json_payload={"type": "transcript_agent", "text": part.text}))
    return frames


def _extract_control_frames(event: Event) -> list[LiveOutboundFrame]:
    """Translate transcription, barge-in, turn-complete, resumption, and error metadata."""
    frames: list[LiveOutboundFrame] = []
    if event.input_transcription and event.input_transcription.text:
        frames.append(
            LiveOutboundFrame(json_payload={"type": "transcript_user", "text": event.input_transcription.text})
        )
    if event.output_transcription and event.output_transcription.text:
        frames.append(
            LiveOutboundFrame(json_payload={"type": "transcript_agent", "text": event.output_transcription.text})
        )
    if event.interrupted:
        frames.append(LiveOutboundFrame(json_payload={"type": "interrupted"}))
    if event.turn_complete:
        frames.append(LiveOutboundFrame(json_payload={"type": "turn_complete"}))
    update = event.live_session_resumption_update
    if update is not None and update.new_handle:
        frames.append(
            LiveOutboundFrame(
                json_payload={"type": "resumption_update", "resumable": bool(update.resumable)},
                resumption_handle=update.new_handle,
            )
        )
    if event.go_away is not None:
        frames.append(
            LiveOutboundFrame(json_payload={"type": "go_away", "time_left": str(event.go_away.time_left or "")})
        )
    if event.error_message:
        frames.append(LiveOutboundFrame(json_payload={"type": "error", "message": event.error_message}))
    return frames


def _extract_event_token_count(event: Event) -> int:
    """Read total token consumption from an ADK Live event's usage metadata."""
    usage = getattr(event, "usage_metadata", None)
    if usage is None:
        return 0
    total = getattr(usage, "total_token_count", None)
    if total is not None:
        return int(total)
    prompt = int(getattr(usage, "prompt_token_count", 0) or 0)
    candidates = int(getattr(usage, "candidates_token_count", 0) or 0)
    return prompt + candidates


def translate_live_event(event: Event) -> list[LiveOutboundFrame]:
    """Convert one ADK ``Event`` from ``Runner.run_live`` into zero or more WS frames."""
    has_output_tx = bool(event.output_transcription and event.output_transcription.text)
    frames = [
        *_extract_content_frames(event, has_output_tx=has_output_tx),
        *_extract_control_frames(event),
    ]
    tokens = _extract_event_token_count(event)
    if tokens > 0:
        if frames:
            frames[-1] = replace(frames[-1], token_count=tokens)
        else:
            frames.append(LiveOutboundFrame(token_count=tokens))
    return frames


class ADKLiveOrchestrator:
    """Runs 1-on-1 Gemini Live voice sessions via ADK ``Runner.run_live()``."""

    def __init__(
        self,
        *,
        session_service: BaseSessionService,
        database_service: DatabaseService | None = None,
        model_factory: LiveModelFactory | None = None,
        model_armor_client: ModelArmorAsyncClient | None = None,
    ) -> None:
        """Initialize the Live orchestrator with shared ADK session storage."""
        self._session_service = session_service
        self._db = database_service
        self._model_factory = model_factory or _default_live_model_factory
        self._model_armor_client = model_armor_client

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
        """Append concise whiteboard tool guidance when ``whiteboard_enabled`` is True."""
        if not spec.whiteboard_enabled:
            return spec.system_prompt
        extra = (
            "\n\n## Shared Whiteboard\n"
            "You can call `draw_on_whiteboard` non-blockingly while speaking to draw equal groups "
            "(`add_group`), plot lines (`plot_linear_equation`), or annotate/highlight elements."
        )
        if spec.representation_rules.strip():
            extra += f"\nRepresentation rules: {spec.representation_rules.strip()}"
        return spec.system_prompt + extra

    def _build_runner(
        self,
        spec: LiveSessionSpec,
        out_queue: asyncio.Queue[LiveOutboundFrame | object],
    ) -> tuple[Runner, bool]:
        """Build an ADK ``Runner`` wrapping the Live student agent and optional whiteboard tool."""
        live_model = self._model_factory()
        model_client = getattr(live_model, "client", None)
        is_vertexai = (
            bool(getattr(model_client, "vertexai", False))
            if model_client is not None
            else settings.GEMINI_LIVE_BACKEND == GeminiLiveBackend.VERTEXAI
        )
        tools: list[Any] = []
        if spec.whiteboard_enabled and self._db is not None:

            async def _emit_board_update(payload: dict[str, Any]) -> None:
                await out_queue.put(LiveOutboundFrame(json_payload=payload))

            tools.append(
                build_live_whiteboard_tool(
                    LiveWhiteboardToolDeps(
                        run_id=spec.run_id,
                        student_id=spec.agent_id,
                        database_service=self._db,
                        on_board_updated=_emit_board_update,
                    )
                )
            )
        agent = LlmAgent(
            name=_safe_agent_name(spec.agent_name),
            model=live_model,
            instruction=self._build_instruction(spec),
            tools=tools,
            generate_content_config=types.GenerateContentConfig(
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        plugins = _build_model_armor_plugins(
            template_name=settings.MODEL_ARMOR_TEMPLATE,
            client=self._model_armor_client,
        )
        app = App(name=ADK_APP_NAME, root_agent=agent, plugins=plugins)
        return Runner(app=app, session_service=self._session_service), is_vertexai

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

    async def open_live_stream(
        self,
        spec: LiveSessionSpec,
        queue: LiveRequestQueue,
    ) -> AsyncIterator[LiveOutboundFrame]:
        """Yield outbound WebSocket frames from an active ADK ``Runner.run_live`` stream."""
        await self._ensure_session(spec.run_id, spec.user_id)
        out_queue: asyncio.Queue[LiveOutboundFrame | object] = asyncio.Queue()
        runner, is_vertexai = self._build_runner(spec, out_queue)
        run_config = build_live_run_config(
            spec.voice_name,
            is_vertexai=is_vertexai,
            resumption_handle=spec.resumption_handle,
        )
        trace_meta = {
            "scenario_id": spec.scenario_id,
            "scenario_name": spec.scenario_name,
            "agent_id": spec.agent_id,
            "agent_name": spec.agent_name,
            "model": settings.GEMINI_LIVE_MODEL,
            "live_backend": settings.GEMINI_LIVE_BACKEND.value,
            "whiteboard_enabled": spec.whiteboard_enabled,
        }
        logger.info(
            "adk_live_session_started",
            run_id=spec.run_id,
            scenario_id=spec.scenario_id,
            agent_id=spec.agent_id,
            model=settings.GEMINI_LIVE_MODEL,
            resumed=bool(spec.resumption_handle),
            whiteboard_enabled=spec.whiteboard_enabled,
        )
        with adk_trace_context(
            run_id=spec.run_id,
            research_subject_id=spec.research_subject_id,
            metadata=trace_meta,
            trace_name="one_on_one_live",
        ):
            pump_task = asyncio.create_task(self._pump_runner_events(runner, spec, queue, run_config, out_queue))
            try:
                while True:
                    item = await out_queue.get()
                    if item is _LIVE_STREAM_END:
                        return
                    assert isinstance(item, LiveOutboundFrame)  # noqa: S101
                    yield item
            finally:
                if not pump_task.done():
                    pump_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await pump_task
