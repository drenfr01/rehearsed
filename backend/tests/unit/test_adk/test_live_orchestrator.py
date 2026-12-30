"""Unit tests for ADK Live orchestration, ConfiguredGemini Live client, and RunConfig."""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from google import genai
from google.adk.agents import LiveRequestQueue
from google.adk.agents.run_config import StreamingMode
from google.adk.events import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.models.base_llm_connection import BaseLlmConnection
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.core.adk.live_orchestrator import (
    ADKLiveOrchestrator,
    LiveSessionSpec,
    build_live_run_config,
    safe_agent_name,
    translate_live_event,
)
from app.core.adk.models import ConfiguredGemini, build_live_client
from app.core.adk.orchestrator import ADK_APP_NAME, _extract_event_messages
from app.core.adk.prompts import OneOnOnePromptParams, build_one_on_one_system_prompt
from app.core.config import GeminiLiveBackend, settings


class _DummyLiveLlm(BaseLlm):
    """Minimal ``BaseLlm`` stub satisfying ADK ``LlmAgent`` validation."""

    model: str = "gemini-live-1"
    client: object = None

    async def generate_content_async(
        self,
        llm_request: LlmRequest,
        stream: bool = False,
    ) -> AsyncIterator[LlmResponse]:
        del llm_request, stream
        if False:
            yield LlmResponse()


def _sample_spec() -> LiveSessionSpec:
    return LiveSessionSpec(
        run_id="run-live-1",
        user_id=7,
        research_subject_id="subj_abc123",
        scenario_id=1,
        scenario_name="Fish Tank",
        agent_id="agent-maya",
        agent_name="Maya!",
        system_prompt="You are Maya.",
        voice_name="Aoede",
        initial_prompt="Introduce yourself.",
        resumption_handle="handle-prev",
    )


@pytest.mark.unit
class TestBuildOneOnOneSystemPrompt:
    """Verify 1-on-1 persona prompt rendering."""

    def test_renders_all_sections(self) -> None:
        prompt = build_one_on_one_system_prompt(
            OneOnOnePromptParams(
                scenario_name="Math Class",
                scenario_overview="Fractions discussion",
                scenario_instructions="Guide gently",
                agent_name="Alex",
                agent_personality="Curious",
                agent_objective="Learn fractions",
                agent_instructions="Ask questions",
                agent_constraints="Stay in character",
                agent_context="Grade 5",
            )
        )
        assert "You are Alex" in prompt
        assert "Math Class" in prompt
        assert "## Scenario Instructions" in prompt
        assert "## Conversation Guidelines" in prompt


@pytest.mark.unit
class TestLiveClientAndRunConfig:
    """Verify mixed AI Studio vs Vertex AI client isolation and Live RunConfig tuning."""

    def test_build_live_client_ai_studio_uses_api_key_and_optional_version(self) -> None:
        with patch("app.core.adk.models.genai.Client") as mock_client_cls:
            build_live_client(
                backend=GeminiLiveBackend.AI_STUDIO,
                api_key="paid-ai-studio-key",
                api_version="v1alpha",
            )
            call_kwargs = mock_client_cls.call_args.kwargs
            assert call_kwargs["vertexai"] is False
            assert call_kwargs["api_key"] == "paid-ai-studio-key"
            assert call_kwargs["http_options"].api_version == "v1alpha"

    def test_build_live_client_ai_studio_ignores_vertexai_env_vars(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "TRUE")
        monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "proj-1")
        monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "global")
        client = build_live_client(
            backend=GeminiLiveBackend.AI_STUDIO,
            api_key="paid-ai-studio-key",
            api_version="",
        )
        assert client.vertexai is False

    def test_build_live_client_vertexai_uses_separate_live_location(self) -> None:
        with (
            patch.object(settings, "GOOGLE_CLOUD_PROJECT", "proj-1"),
            patch.object(settings, "GOOGLE_CLOUD_LOCATION", "global"),
            patch.object(settings, "GEMINI_LIVE_LOCATION", "us-central1"),
            patch("app.core.adk.models.genai.Client") as mock_client_cls,
        ):
            build_live_client(backend=GeminiLiveBackend.VERTEXAI, api_version="")
            call_kwargs = mock_client_cls.call_args.kwargs
            assert call_kwargs["vertexai"] is True
            assert call_kwargs["project"] == "proj-1"
            assert call_kwargs["location"] == "us-central1"
            assert call_kwargs["http_options"] is None

    def test_default_live_backend_prefers_vertexai(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from app.core.config import Settings

        monkeypatch.delenv("GEMINI_LIVE_BACKEND", raising=False)
        fresh = Settings()
        assert fresh.GEMINI_LIVE_BACKEND == GeminiLiveBackend.VERTEXAI

    def test_resolve_live_backend_routes_gemini_live_1_to_ai_studio_and_others_to_vertex(self) -> None:
        from app.core.adk.models import resolve_live_backend

        with patch.object(settings, "GEMINI_LIVE_BACKEND", GeminiLiveBackend.VERTEXAI):
            assert resolve_live_backend("gemini-live-1") == GeminiLiveBackend.AI_STUDIO
            assert resolve_live_backend("GEMINI-LIVE-1") == GeminiLiveBackend.AI_STUDIO
            assert resolve_live_backend("gemini-3.8-live") == GeminiLiveBackend.VERTEXAI
            assert resolve_live_backend("gemini-live-1", override=GeminiLiveBackend.VERTEXAI) == (
                GeminiLiveBackend.VERTEXAI
            )

    def test_build_live_client_resolves_backend_from_model_name(self) -> None:
        with (
            patch.object(settings, "GEMINI_LIVE_BACKEND", GeminiLiveBackend.VERTEXAI),
            patch.object(settings, "GOOGLE_CLOUD_PROJECT", "proj-1"),
            patch.object(settings, "GEMINI_LIVE_LOCATION", "us-central1"),
            patch.object(settings, "GEMINI_LIVE_API_KEY", "paid-ai-studio-key"),
            patch("app.core.adk.models.genai.Client") as mock_client_cls,
        ):
            build_live_client(model="gemini-live-1", api_version="")
            assert mock_client_cls.call_args.kwargs["vertexai"] is False
            assert mock_client_cls.call_args.kwargs["api_key"] == "paid-ai-studio-key"

            build_live_client(model="gemini-3.8-live", api_version="")
            assert mock_client_cls.call_args.kwargs["vertexai"] is True
            assert mock_client_cls.call_args.kwargs["location"] == "us-central1"

    def test_build_live_client_ai_studio_requires_api_key(self) -> None:
        with (
            patch.object(settings, "GEMINI_LIVE_API_KEY", ""),
            pytest.raises(ValueError, match="GEMINI_LIVE_API_KEY is required"),
        ):
            build_live_client(model="gemini-live-1", api_key="")

    def test_build_live_client_ai_studio_defaults_api_version_to_v1alpha(self) -> None:
        with (
            patch.object(settings, "GEMINI_LIVE_API_VERSION", ""),
            patch.object(settings, "GEMINI_LIVE_API_KEY", "paid-ai-studio-key"),
            patch("app.core.adk.models.genai.Client") as mock_client_cls,
        ):
            build_live_client(model="gemini-live-1")
            call_kwargs = mock_client_cls.call_args.kwargs
            assert call_kwargs["vertexai"] is False
            assert call_kwargs["http_options"].api_version == "v1alpha"

    def test_configured_gemini_for_live_injects_client_and_model(self) -> None:
        fake_client = MagicMock(spec=genai.Client)
        model = ConfiguredGemini.for_live(model="gemini-live-1", client=fake_client)
        assert model.model == "gemini-live-1"
        assert model.client is fake_client

    def test_build_live_run_config_respects_ai_studio_vs_vertexai_resumption(self) -> None:
        ai_cfg = build_live_run_config("Aoede", is_vertexai=False, resumption_handle="h1")
        assert ai_cfg.streaming_mode == StreamingMode.BIDI
        assert ai_cfg.response_modalities == [types.Modality.AUDIO]
        assert ai_cfg.speech_config is not None
        assert ai_cfg.speech_config.language_code == settings.GEMINI_LIVE_LANGUAGE_CODE
        assert ai_cfg.realtime_input_config is not None
        vad = ai_cfg.realtime_input_config.automatic_activity_detection
        assert vad is not None
        assert vad.silence_duration_ms == settings.GEMINI_LIVE_VAD_SILENCE_MS
        assert ai_cfg.context_window_compression is not None
        assert ai_cfg.session_resumption is not None
        assert ai_cfg.session_resumption.handle == "h1"
        assert ai_cfg.session_resumption.transparent is None

        vx_cfg = build_live_run_config("Aoede", is_vertexai=True, resumption_handle="h2")
        assert vx_cfg.session_resumption is not None
        assert vx_cfg.session_resumption.handle == "h2"
        assert vx_cfg.session_resumption.transparent is True


@pytest.mark.unit
class TestTranslateLiveEvent:
    """Verify ADK Live Event -> binary/JSON outbound frame translation."""

    def test_translates_audio_transcriptions_interrupted_resumption_and_error(self) -> None:
        event = Event(
            author="maya",
            content=types.Content(
                role="model",
                parts=[
                    types.Part(inline_data=types.Blob(data=b"\x01\x02\x03\x04", mime_type="audio/pcm")),
                    types.Part(text="duplicate text skipped"),
                ],
            ),
            input_transcription=types.Transcription(text="Hello Maya", finished=True),
            output_transcription=types.Transcription(text="Hi teacher!", finished=False),
            interrupted=True,
            turn_complete=True,
            live_session_resumption_update=types.LiveServerSessionResumptionUpdate(
                new_handle="handle-2",
                resumable=True,
            ),
            go_away=types.LiveServerGoAway(time_left="30s"),
            error_message="minor warning",
        )
        frames = translate_live_event(event)
        assert frames[0].audio_bytes == b"\x01\x02\x03\x04"
        assert frames[0].is_conversation_activity is True
        payloads = [f.json_payload for f in frames if f.json_payload is not None]
        assert payloads == [
            {"type": "transcript_user", "text": "Hello Maya", "is_final": True},
            {"type": "transcript_agent", "text": "Hi teacher!", "is_final": False},
            {"type": "interrupted"},
            {"type": "turn_complete"},
            {"type": "resumption_update", "resumable": True},
            {"type": "error", "message": "minor warning"},
        ]
        resumption_frames = [f for f in frames if f.resumption_handle == "handle-2"]
        assert len(resumption_frames) == 1
        assert resumption_frames[0].is_conversation_activity is False

    def test_voice_activity_emits_activity_marker_without_ws_payload(self) -> None:
        event = Event(
            author="maya",
            voice_activity=types.VoiceActivity(voice_activity_type=types.VoiceActivityType.ACTIVITY_START),
        )
        frames = translate_live_event(event)
        assert len(frames) == 1
        assert frames[0].audio_bytes is None
        assert frames[0].json_payload is None
        assert frames[0].is_conversation_activity is True

    def test_extracts_non_thought_text_when_no_output_transcription(self) -> None:
        event = Event(
            author="maya",
            content=types.Content(
                role="model",
                parts=[
                    types.Part(text="thinking...", thought=True),
                    types.Part(text="Spoken fallback"),
                ],
            ),
        )
        frames = translate_live_event(event)
        assert len(frames) == 1
        assert frames[0].json_payload == {
            "type": "transcript_agent",
            "text": "Spoken fallback",
            "is_final": True,
        }
        assert frames[0].is_conversation_activity is True

    def test_safe_agent_name_normalizes_display_names(self) -> None:
        assert safe_agent_name("Maya Chen!") == "maya_chen"
        assert safe_agent_name("42nd Student") == "student_42nd_student"
        assert safe_agent_name("!!!") == "student_live_agent"

    def test_extract_event_messages_skips_partial_and_reads_live_transcriptions(self) -> None:
        partial_ev = Event(
            author="maya",
            partial=True,
            input_transcription=types.Transcription(text="Hel"),
        )
        assert _extract_event_messages(partial_ev) == []

        live_ev = Event(
            author="maya",
            input_transcription=types.Transcription(text="What is 12 / 4?", finished=True),
            output_transcription=types.Transcription(text="3!", finished=True),
        )
        msgs = _extract_event_messages(live_ev)
        assert msgs == [
            {"author": "user", "text": "What is 12 / 4?", "metadata": {}},
            {"author": "maya", "text": "3!", "metadata": {}},
        ]


@pytest.mark.unit
class TestADKLiveOrchestrator:
    """Verify ``ADKLiveOrchestrator`` session creation, tracing, and event streaming."""

    async def test_open_live_stream_creates_session_and_yields_frames(self) -> None:
        session_service = InMemorySessionService()
        orchestrator = ADKLiveOrchestrator(
            session_service=session_service,
            model_factory=lambda: _DummyLiveLlm(client=SimpleNamespace(vertexai=False)),
        )
        spec = _sample_spec()
        queue = LiveRequestQueue()

        async def _fake_run_live(**_kwargs):
            yield Event(
                author="maya",
                content=types.Content(
                    role="model",
                    parts=[types.Part(inline_data=types.Blob(data=b"\x00\x01", mime_type="audio/pcm"))],
                ),
            )
            yield Event(author="maya", turn_complete=True)

        with patch("app.core.adk.live_orchestrator.Runner.run_live", side_effect=_fake_run_live):
            frames = [frame async for frame in orchestrator.open_live_stream(spec, queue)]

        assert len(frames) == 2
        assert frames[0].audio_bytes == b"\x00\x01"
        assert frames[1].json_payload == {"type": "turn_complete"}

        stored = await session_service.get_session(
            app_name=ADK_APP_NAME,
            user_id=str(spec.user_id),
            session_id=spec.run_id,
        )
        assert stored is not None

    def test_build_app_applies_spec_model_and_thinking_level_and_reuses_live_client(self) -> None:
        from app.models.agent_llm_config import ThinkingLevel

        fake_client = MagicMock(spec=genai.Client)
        fake_client.vertexai = False
        orchestrator = ADKLiveOrchestrator(
            session_service=InMemorySessionService(),
            live_client=fake_client,
        )
        spec = LiveSessionSpec(
            run_id="run-live-2",
            user_id=7,
            research_subject_id="subj_abc123",
            scenario_id=1,
            scenario_name="Fish Tank",
            agent_id="agent-maya",
            agent_name="Maya!",
            system_prompt="You are Maya.",
            voice_name="Aoede",
            initial_prompt="Introduce yourself.",
            model_name="gemini-live-1",
            thinking_level=ThinkingLevel.MEDIUM,
        )
        app, is_vertexai = orchestrator._build_app(spec)
        assert is_vertexai is False
        root = app.root_agent
        cfg = root.generate_content_config
        assert cfg is not None and cfg.thinking_config is not None
        assert cfg.thinking_config.thinking_level == types.ThinkingLevel.MEDIUM
        assert cfg.thinking_config.thinking_budget is None
        assert root.model.model == "gemini-live-1"
        assert root.model.client is fake_client

    def test_build_app_omits_thinking_config_for_gemini_3_8_live(self) -> None:
        from app.models.agent_llm_config import ThinkingLevel

        fake_client = MagicMock(spec=genai.Client)
        fake_client.vertexai = True
        orchestrator = ADKLiveOrchestrator(
            session_service=InMemorySessionService(),
            live_client=fake_client,
        )
        spec = LiveSessionSpec(
            run_id="run-live-3",
            user_id=7,
            research_subject_id="subj_abc123",
            scenario_id=1,
            scenario_name="Fish Tank",
            agent_id="agent-maya",
            agent_name="Maya",
            system_prompt="You are Maya.",
            voice_name="Aoede",
            initial_prompt="Introduce yourself.",
            model_name="gemini-3.8-live",
            thinking_level=ThinkingLevel.MINIMAL,
        )
        app, is_vertexai = orchestrator._build_app(spec)
        assert is_vertexai is True
        root = app.root_agent
        assert root.generate_content_config is None or root.generate_content_config.thinking_config is None
        assert root.model.model == "gemini-3.8-live"

    def test_build_app_selects_matching_backend_client_per_model(self) -> None:
        from app.models.agent_llm_config import ThinkingLevel

        ai_client = MagicMock(spec=genai.Client)
        ai_client.vertexai = False
        vertex_client = MagicMock(spec=genai.Client)
        vertex_client.vertexai = True
        orchestrator = ADKLiveOrchestrator(
            session_service=InMemorySessionService(),
            live_clients={
                GeminiLiveBackend.AI_STUDIO: ai_client,
                GeminiLiveBackend.VERTEXAI: vertex_client,
            },
        )
        live_1_spec = LiveSessionSpec(
            run_id="run-live-1",
            user_id=7,
            research_subject_id="subj_abc123",
            scenario_id=1,
            scenario_name="Fish Tank",
            agent_id="agent-maya",
            agent_name="Maya",
            system_prompt="You are Maya.",
            voice_name="Aoede",
            initial_prompt="Introduce yourself.",
            model_name="gemini-live-1",
            thinking_level=ThinkingLevel.MINIMAL,
        )
        live_38_spec = LiveSessionSpec(
            run_id="run-live-38",
            user_id=7,
            research_subject_id="subj_abc123",
            scenario_id=1,
            scenario_name="Fish Tank",
            agent_id="agent-maya",
            agent_name="Maya",
            system_prompt="You are Maya.",
            voice_name="Aoede",
            initial_prompt="Introduce yourself.",
            model_name="gemini-3.8-live",
            thinking_level=ThinkingLevel.MINIMAL,
        )
        with patch.object(settings, "GEMINI_LIVE_BACKEND", GeminiLiveBackend.VERTEXAI):
            app_1, is_vertex_1 = orchestrator._build_app(live_1_spec)
            app_38, is_vertex_38 = orchestrator._build_app(live_38_spec)

        assert is_vertex_1 is False
        assert app_1.root_agent.model.client is ai_client
        assert is_vertex_38 is True
        assert app_38.root_agent.model.client is vertex_client

    async def test_stream_contract_with_fake_llm_connection_preserves_partial_and_final_flags(self) -> None:
        """Exercise real ADK Runner.run_live() over a fake BaseLlmConnection."""
        import contextlib

        class _FakeConn(BaseLlmConnection):
            def __init__(self) -> None:
                self._yielded = False

            async def send_history(self, history: list[types.Content]) -> None:
                del history

            async def send_content(self, content: types.Content) -> None:
                del content

            async def send_realtime(self, input) -> None:
                del input

            async def receive(self) -> AsyncIterator[LlmResponse]:
                if self._yielded:
                    return
                self._yielded = True
                yield LlmResponse(
                    output_transcription=types.Transcription(text="Hi ", finished=False),
                    partial=True,
                )
                yield LlmResponse(
                    output_transcription=types.Transcription(text="teacher!", finished=False),
                    partial=True,
                )
                yield LlmResponse(
                    output_transcription=types.Transcription(text="Hi teacher!", finished=True),
                    partial=False,
                )
                yield LlmResponse(turn_complete=True)

            async def close(self) -> None:
                return

        class _ConnLlm(_DummyLiveLlm):
            @contextlib.asynccontextmanager
            async def connect(self, llm_request: LlmRequest) -> AsyncIterator[BaseLlmConnection]:
                del llm_request
                yield _FakeConn()

        session_service = InMemorySessionService()
        orchestrator = ADKLiveOrchestrator(
            session_service=session_service,
            model_factory=lambda: _ConnLlm(client=SimpleNamespace(vertexai=False)),
        )
        spec = _sample_spec()
        queue = LiveRequestQueue()
        queue.close()

        frames = [frame async for frame in orchestrator.open_live_stream(spec, queue)]
        payloads = [f.json_payload for f in frames if f.json_payload is not None]
        assert payloads == [
            {"type": "transcript_agent", "text": "Hi ", "is_final": False},
            {"type": "transcript_agent", "text": "teacher!", "is_final": False},
            {"type": "transcript_agent", "text": "Hi teacher!", "is_final": True},
            {"type": "turn_complete"},
        ]


@pytest.mark.unit
def test_build_live_run_config_falls_back_from_custom_tts_voice_id() -> None:
    """Custom TTS voice_... IDs fall back safely to a prebuilt voice for Gemini Live."""
    from app.core.adk.live_orchestrator import DEFAULT_LIVE_FALLBACK_VOICE

    cfg = build_live_run_config("voice_custom_ash_123", is_vertexai=False)
    assert cfg.speech_config is not None
    assert cfg.speech_config.voice_config is not None
    assert cfg.speech_config.voice_config.prebuilt_voice_config is not None
    assert cfg.speech_config.voice_config.prebuilt_voice_config.voice_name == DEFAULT_LIVE_FALLBACK_VOICE


@pytest.mark.unit
def test_resolve_live_voice_name_uses_configured_fallback_for_prompted_voice() -> None:
    """Prompted custom voices resolve to live_fallback_voice_name or default for 1-on-1 Live."""
    from app.models.agent import AgentVoice, VoiceType
    from app.services.live_session import _DEFAULT_VOICE, _resolve_live_voice_name

    prebuilt = AgentVoice(voice_name="Fenrir", voice_type=VoiceType.PREBUILT.value)
    assert _resolve_live_voice_name(prebuilt) == "Fenrir"

    custom_with_fallback = AgentVoice(
        voice_name="voice_ash_99",
        display_name="Ash (8th Grader)",
        voice_type=VoiceType.PROMPTED.value,
        live_fallback_voice_name="Puck",
    )
    assert _resolve_live_voice_name(custom_with_fallback) == "Puck"

    custom_without_fallback = AgentVoice(
        voice_name="voice_sage_99",
        display_name="Sage",
        voice_type=VoiceType.PROMPTED.value,
    )
    assert _resolve_live_voice_name(custom_without_fallback) == _DEFAULT_VOICE
    assert _resolve_live_voice_name(None) == _DEFAULT_VOICE
