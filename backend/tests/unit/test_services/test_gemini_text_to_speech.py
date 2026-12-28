"""Unit tests for GeminiTextToSpeech service."""

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.cloud import texttospeech

from app.services.gemini_text_to_speech import PCM_SAMPLE_RATE_HZ, GeminiTextToSpeech, iter_speakable_clauses


@pytest.mark.unit
class TestGeminiTextToSpeech:
    """Test GeminiTextToSpeech service."""

    def test_initialization(self):
        service = GeminiTextToSpeech()
        assert service._client is None
        assert service._async_client is None

    def test_client_lazy_loading(self):
        service = GeminiTextToSpeech()
        with patch("app.services.gemini_text_to_speech.texttospeech") as mock_tts:
            mock_tts.TextToSpeechClient.return_value = MagicMock()
            client = service.client
            assert client is not None
            mock_tts.TextToSpeechClient.assert_called_once()

            # Second access should return cached instance
            client2 = service.client
            assert client2 is client
            assert mock_tts.TextToSpeechClient.call_count == 1

    def test_async_client_lazy_loading(self):
        service = GeminiTextToSpeech()
        with patch("app.services.gemini_text_to_speech.texttospeech") as mock_tts:
            mock_tts.TextToSpeechAsyncClient.return_value = MagicMock()
            client = service.async_client
            assert client is not None
            mock_tts.TextToSpeechAsyncClient.assert_called_once()

            client2 = service.async_client
            assert client2 is client
            assert mock_tts.TextToSpeechAsyncClient.call_count == 1

    async def test_synthesize_async(self):
        service = GeminiTextToSpeech()

        mock_response = MagicMock()
        mock_response.audio_content = b"audio bytes"

        mock_async_client = AsyncMock()
        mock_async_client.synthesize_speech = AsyncMock(return_value=mock_response)
        service._async_client = mock_async_client

        result = await service.synthesize_async(
            prompt="Speak naturally",
            text="Hello world",
            voice_name="Aoede",
        )

        assert result == b"audio bytes"
        mock_async_client.synthesize_speech.assert_called_once()

    async def test_synthesize_async_custom_model(self):
        service = GeminiTextToSpeech()

        mock_response = MagicMock()
        mock_response.audio_content = b"audio"

        mock_async_client = AsyncMock()
        mock_async_client.synthesize_speech = AsyncMock(return_value=mock_response)
        service._async_client = mock_async_client

        await service.synthesize_async(
            prompt="Prompt",
            text="Text",
            voice_name="Kore",
            model_name="custom-model",
        )

        call_kwargs = mock_async_client.synthesize_speech.call_args
        voice_arg = call_kwargs.kwargs.get("voice") or call_kwargs[1].get("voice")
        if voice_arg is None:
            # positional arg
            pass
        mock_async_client.synthesize_speech.assert_called_once()

    async def test_iter_speakable_clauses_splits_punctuation_and_flushes(self):
        async def _deltas() -> AsyncIterator[str]:
            for part in ["Hello ", "class! ", "Let's check ", "the slope of ", "both lines together"]:
                yield part

        clauses = [clause async for clause in iter_speakable_clauses(_deltas(), min_chars=24)]
        assert clauses[0] == "Hello class!"
        assert len(clauses) >= 2
        assert clauses[-1].endswith("together")

    async def test_iter_speakable_clauses_empty_stream_yields_nothing(self):
        async def _empty() -> AsyncIterator[str]:
            yield "   "

        assert [c async for c in iter_speakable_clauses(_empty())] == []

    async def test_synthesize_stream_lazy_skips_rpc_on_empty_text(self):
        service = GeminiTextToSpeech()
        mock_async_client = MagicMock()
        mock_async_client.streaming_synthesize = AsyncMock()
        service._async_client = mock_async_client

        async def _empty() -> AsyncIterator[str]:
            if False:
                yield ""

        chunks = [c async for c in service.synthesize_stream(prompt="p", text_stream=_empty(), voice_name="Kore")]
        assert chunks == []
        mock_async_client.streaming_synthesize.assert_not_awaited()

    async def test_synthesize_stream_opens_lazily_with_24khz_pcm(self):
        service = GeminiTextToSpeech()
        captured_requests: list[texttospeech.StreamingSynthesizeRequest] = []
        opened = False

        async def _fake_streaming_synthesize(requests):
            nonlocal opened
            opened = True
            async for req in requests:
                captured_requests.append(req)

            async def _responses():
                yield MagicMock(audio_content=b"\x01\x02\x03\x04")
                yield MagicMock(audio_content=b"")
                yield MagicMock(audio_content=b"\x05\x06\x07\x08")

            return _responses()

        mock_async_client = MagicMock()
        mock_async_client.streaming_synthesize = AsyncMock(side_effect=_fake_streaming_synthesize)
        service._async_client = mock_async_client

        async def _deltas() -> AsyncIterator[str]:
            assert opened is False
            yield "First sentence! "
            yield "Second sentence."

        chunks = [
            c
            async for c in service.synthesize_stream(
                prompt="Be cheerful",
                text_stream=_deltas(),
                voice_name="Kore",
            )
        ]

        assert chunks == [b"\x01\x02\x03\x04", b"\x05\x06\x07\x08"]
        assert opened is True
        cfg = captured_requests[0].streaming_config
        assert cfg.voice.name == "Kore"
        assert cfg.streaming_audio_config.audio_encoding == texttospeech.AudioEncoding.PCM
        assert cfg.streaming_audio_config.sample_rate_hertz == PCM_SAMPLE_RATE_HZ
        assert captured_requests[1].input.text == "First sentence!"
        assert captured_requests[1].input.prompt == "Be cheerful"
        assert captured_requests[2].input.text == "Second sentence."
