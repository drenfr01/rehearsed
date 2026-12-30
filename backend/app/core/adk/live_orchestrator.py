"""Google ADK Live orchestration for 1-on-1 bidirectional voice conversations."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

from google.adk.agents import LiveRequestQueue, LlmAgent
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.apps.app import App
from google.adk.events import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService
from google.genai import types

from app.core.adk.models import ConfiguredGemini
from app.core.adk.orchestrator import ADK_APP_NAME
from app.core.adk.telemetry import adk_trace_context
from app.core.config import GeminiLiveBackend, settings
from app.core.logging import logger
from app.services.voice_design import is_custom_voice_id

_NON_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]+")
DEFAULT_LIVE_FALLBACK_VOICE = "Aoede"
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


@dataclass(frozen=True, slots=True)
class LiveOutboundFrame:
    """Single WebSocket frame translated from an ADK Live ``Event``."""

    audio_bytes: bytes | None = None
    json_payload: dict[str, Any] | None = None
    resumption_handle: str | None = None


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
        model_factory: LiveModelFactory | None = None,
    ) -> None:
        """Initialize the Live orchestrator with shared ADK session storage."""
        self._session_service = session_service
        self._model_factory = model_factory or _default_live_model_factory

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

    def _build_app(self, spec: LiveSessionSpec) -> tuple[App, bool]:
        """Build an ADK ``App`` wrapping the Live student agent."""
        live_model = self._model_factory()
        model_client = getattr(live_model, "client", None)
        is_vertexai = (
            bool(getattr(model_client, "vertexai", False))
            if model_client is not None
            else settings.GEMINI_LIVE_BACKEND == GeminiLiveBackend.VERTEXAI
        )
        agent = LlmAgent(
            name=_safe_agent_name(spec.agent_name),
            model=live_model,
            static_instruction=spec.system_prompt,
            generate_content_config=types.GenerateContentConfig(
                thinking_config=types.ThinkingConfig(thinking_budget=0),
            ),
        )
        return App(name=ADK_APP_NAME, root_agent=agent), is_vertexai

    async def open_live_stream(
        self,
        spec: LiveSessionSpec,
        queue: LiveRequestQueue,
    ) -> AsyncIterator[LiveOutboundFrame]:
        """Yield outbound WebSocket frames from an active ADK ``Runner.run_live`` stream."""
        await self._ensure_session(spec.run_id, spec.user_id)
        app, is_vertexai = self._build_app(spec)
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
        }
        logger.info(
            "adk_live_session_started",
            run_id=spec.run_id,
            scenario_id=spec.scenario_id,
            agent_id=spec.agent_id,
            model=settings.GEMINI_LIVE_MODEL,
            resumed=bool(spec.resumption_handle),
        )
        with adk_trace_context(
            run_id=spec.run_id,
            research_subject_id=spec.research_subject_id,
            metadata=trace_meta,
            trace_name="one_on_one_live",
        ):
            async with Runner(app=app, session_service=self._session_service) as runner:
                async for event in runner.run_live(
                    user_id=str(spec.user_id),
                    session_id=spec.run_id,
                    live_request_queue=queue,
                    run_config=run_config,
                ):
                    for frame in translate_live_event(event):
                        yield frame
