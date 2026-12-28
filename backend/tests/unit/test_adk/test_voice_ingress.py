"""Unit tests for single-call multimodal Gemini voice ingress."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from google import genai
from google.genai import types

from app.core.adk.types import HistorySummary, StudentProfile
from app.core.adk.voice_ingress import (
    VoiceIngressRequest,
    transcribe_and_route_audio,
    transcribe_audio_only,
)
from app.models.agent_llm_config import ThinkingLevel

_STUDENTS = (
    StudentProfile(id="student_1_ash", name="Ash", objective="Broad solver"),
    StudentProfile(id="student_2_sage", name="Sage", objective="Critiques slope"),
)


def _mock_client(text: str) -> MagicMock:
    client = MagicMock(spec=genai.Client)
    client.aio = MagicMock()
    client.aio.models = MagicMock()
    client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text=text))
    return client


@pytest.mark.unit
class TestVoiceIngress:
    """Verify single-call JSON schema, minimal thinking config, and ID sanitization."""

    async def test_transcribe_and_route_valid_student(self):
        payload = json.dumps(
            {
                "utterance_text": "Sage, why are those lines parallel?",
                "target_student_id": "student_2_sage",
            }
        )
        client = _mock_client(payload)

        result = await transcribe_and_route_audio(
            VoiceIngressRequest(
                audio_bytes=b"fake-webm-bytes",
                mime_type="audio/webm",
                model_name="gemini-helium",
                thinking_level=ThinkingLevel.MINIMAL,
                students=_STUDENTS,
                recent_history=[HistorySummary(speaker="Teacher", text="Look at the graph.")],
            ),
            client=client,
        )

        assert result.utterance_text == "Sage, why are those lines parallel?"
        assert result.target_student_id == "student_2_sage"
        assert result.stt_ms >= 0.0

        call_kwargs = client.aio.models.generate_content.call_args.kwargs
        assert call_kwargs["model"] == "gemini-helium"
        assert call_kwargs["config"].response_mime_type == "application/json"
        assert call_kwargs["config"].max_output_tokens == 256
        assert call_kwargs["config"].thinking_config.thinking_level == types.ThinkingLevel.MINIMAL
        assert call_kwargs["contents"][0].inline_data.data == b"fake-webm-bytes"

    async def test_unknown_target_student_id_sanitized_to_none(self):
        payload = json.dumps(
            {
                "utterance_text": "What do you notice?",
                "target_student_id": "nonexistent_student",
            }
        )
        result = await transcribe_and_route_audio(
            VoiceIngressRequest(
                audio_bytes=b"audio",
                mime_type="audio/webm",
                model_name="gemini-helium",
                thinking_level=ThinkingLevel.MINIMAL,
                students=_STUDENTS,
            ),
            client=_mock_client(payload),
        )
        assert result.utterance_text == "What do you notice?"
        assert result.target_student_id is None

    async def test_transcribe_audio_only_returns_trimmed_text(self):
        client = _mock_client("  How many fish in each tank?  ")
        text = await transcribe_audio_only(b"webm-bytes", client=client)
        assert text == "How many fish in each tank?"
