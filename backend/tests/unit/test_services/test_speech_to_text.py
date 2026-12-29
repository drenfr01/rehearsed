"""Unit tests for the Gemini-backed SpeechToTextService compatibility shim."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from google import genai

from app.services.speech_to_text import SpeechToTextService


def _mock_client(*, text: str = "", raise_error: Exception | None = None) -> MagicMock:
    client = MagicMock(spec=genai.Client)
    client.aio = MagicMock()
    client.aio.models = MagicMock()
    if raise_error is not None:
        client.aio.models.generate_content = AsyncMock(side_effect=raise_error)
    else:
        client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text=text))
    return client


@pytest.mark.unit
class TestSpeechToTextService:
    """Verify legacy SpeechToTextService shim delegates cleanly to Gemini."""

    async def test_transcribe_audio_success(self):
        service = SpeechToTextService(client=_mock_client(text="Hello world"))
        assert await service.transcribe_audio(b"fake audio") == "Hello world"

    async def test_transcribe_audio_empty_returns_empty_string(self):
        service = SpeechToTextService(client=_mock_client(text="   "))
        assert await service.transcribe_audio(b"silence") == ""

    async def test_transcribe_audio_exception_returns_none(self):
        service = SpeechToTextService(client=_mock_client(raise_error=RuntimeError("API Error")))
        assert await service.transcribe_audio(b"bad audio") is None
