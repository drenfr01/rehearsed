"""Unit tests for Vertex AI google.genai GeminiTextToSpeech service."""

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import Request
from google.genai import types

from app.api.v1 import deps
from app.core.config import settings
from app.services.gemini_text_to_speech import (
    DEFAULT_MAX_CONCURRENT_CLAUSES,
    GeminiTextToSpeech,
    iter_speakable_clauses,
)


def _audio_chunk(*payloads: bytes | None) -> SimpleNamespace:
    """Build a fake ``GenerateContentResponse`` carrying inline audio parts."""
    parts = [
        SimpleNamespace(inline_data=SimpleNamespace(data=payload) if payload is not None else None)
        for payload in payloads
    ]
    candidate = SimpleNamespace(content=SimpleNamespace(parts=parts))
    return SimpleNamespace(candidates=[candidate])


def _make_fake_genai_client(*, generate_content=None, generate_content_stream=None) -> MagicMock:
    """Construct a fake ``google.genai.Client`` with async model methods."""
    models = MagicMock()
    models.generate_content = AsyncMock(side_effect=generate_content)
    models.generate_content_stream = AsyncMock(side_effect=generate_content_stream)
    return MagicMock(aio=MagicMock(models=models))


@pytest.mark.unit
class TestGeminiTextToSpeech:
    """Test GeminiTextToSpeech backed by Vertex AI google.genai."""

    def test_defaults_target_gemini_38_flash_lite_tts_on_global(self):
        assert settings.TTS_MODEL == "gemini-3.8-flash-lite-tts"
        assert settings.TTS_LOCATION == "global"
        assert settings.TTS_LANGUAGE_CODE == ""

    def test_initialization_and_injected_client(self):
        default_service = GeminiTextToSpeech()
        assert default_service._genai_client is None

        injected = _make_fake_genai_client()
        bound_service = GeminiTextToSpeech(genai_client=injected)
        assert bound_service.client is injected

    def test_client_lazy_loading_uses_tts_location(self):
        service = GeminiTextToSpeech()
        fake_client = _make_fake_genai_client()
        with patch("app.services.gemini_text_to_speech.build_vertex_client", return_value=fake_client) as mock_build:
            first = service.client
            second = service.client
            assert first is fake_client
            assert second is fake_client
            mock_build.assert_called_once_with(location=settings.TTS_LOCATION)

    async def test_synthesize_async_uses_speech_metadata_and_audio_modality(self):
        fake_client = _make_fake_genai_client(
            generate_content=lambda **_kw: _audio_chunk(b"\x01\x02", None, b"\x03\x04"),
        )
        service = GeminiTextToSpeech(genai_client=fake_client)

        result = await service.synthesize_async(
            prompt="Speak naturally",
            text="Hello world",
            voice_name="Aoede",
        )

        assert result == b"\x01\x02\x03\x04"
        call = fake_client.aio.models.generate_content.call_args
        assert call.kwargs["model"] == settings.TTS_MODEL
        contents = call.kwargs["contents"]
        assert len(contents) == 1
        part = contents[0].parts[0]
        assert part.text == "Hello world"
        assert part.speech_metadata == types.SpeechMetadata(style="Speak naturally")
        config = call.kwargs["config"]
        assert config.response_modalities == ["AUDIO"]
        assert config.speech_config.language_code is None
        assert config.speech_config.voice_config.prebuilt_voice_config.voice_name == "Aoede"

    async def test_synthesize_async_respects_explicit_language_code(self, monkeypatch):
        monkeypatch.setattr(settings, "TTS_LANGUAGE_CODE", "en-GB")
        fake_client = _make_fake_genai_client(generate_content=lambda **_kw: _audio_chunk(b"pcm"))
        service = GeminiTextToSpeech(genai_client=fake_client)

        await service.synthesize_async(prompt="", text="Quite right.", voice_name="voice_custom_uk_01")

        config = fake_client.aio.models.generate_content.call_args.kwargs["config"]
        assert config.speech_config.language_code == "en-GB"

    async def test_synthesize_async_skips_rpc_on_blank_text_and_supports_custom_model(self):
        fake_client = _make_fake_genai_client(generate_content=lambda **_kw: _audio_chunk(b"pcm"))
        service = GeminiTextToSpeech(genai_client=fake_client)

        assert await service.synthesize_async(prompt="p", text="   ", voice_name="Kore") == b""
        fake_client.aio.models.generate_content.assert_not_awaited()

        audio = await service.synthesize_async(
            prompt="   ",
            text="Check slope.",
            voice_name="Kore",
            model_name="gemini-3.8-flash-tts",
        )
        assert audio == b"pcm"
        call = fake_client.aio.models.generate_content.call_args
        assert call.kwargs["model"] == "gemini-3.8-flash-tts"
        assert call.kwargs["contents"][0].parts[0].speech_metadata is None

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
        fake_client = _make_fake_genai_client()
        service = GeminiTextToSpeech(genai_client=fake_client)

        async def _empty() -> AsyncIterator[str]:
            if False:
                yield ""

        chunks = [c async for c in service.synthesize_stream(prompt="p", text_stream=_empty(), voice_name="Kore")]
        assert chunks == []
        fake_client.aio.models.generate_content_stream.assert_not_awaited()

    async def test_synthesize_stream_pipelines_clauses_and_preserves_order(self):
        clause_two_started = asyncio.Event()
        clause_one_finish = asyncio.Event()
        captured_calls: list[dict] = []

        async def _fake_stream(**kwargs):
            captured_calls.append(kwargs)
            text = kwargs["contents"][0].parts[0].text
            if text == "First sentence!":

                async def _gen_one():
                    yield _audio_chunk(b"c1-a")
                    # Wait until clause 2 has started concurrently to prove pipelining.
                    await asyncio.wait_for(clause_two_started.wait(), timeout=2.0)
                    clause_one_finish.set()
                    yield _audio_chunk(b"", b"c1-b")

                return _gen_one()

            clause_two_started.set()

            async def _gen_two():
                # Emit immediately even before clause 1 finishes; consumer must still order c1 before c2.
                yield _audio_chunk(b"c2-a")
                yield _audio_chunk(b"c2-b")

            return _gen_two()

        fake_client = _make_fake_genai_client(generate_content_stream=_fake_stream)
        service = GeminiTextToSpeech(genai_client=fake_client)

        async def _deltas() -> AsyncIterator[str]:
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

        assert chunks == [b"c1-a", b"c1-b", b"c2-a", b"c2-b"]
        assert clause_two_started.is_set()
        assert clause_one_finish.is_set()
        assert len(captured_calls) == 2
        assert captured_calls[0]["model"] == settings.TTS_MODEL
        assert captured_calls[0]["contents"][0].parts[0].speech_metadata == types.SpeechMetadata(style="Be cheerful")
        assert captured_calls[1]["contents"][0].parts[0].speech_metadata == types.SpeechMetadata(style="Be cheerful")

    async def test_synthesize_stream_caps_concurrent_clause_rpcs(self):
        in_flight = 0
        max_in_flight = 0

        async def _fake_stream(**_kwargs):
            nonlocal in_flight, max_in_flight
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)

            async def _gen():
                nonlocal in_flight
                try:
                    await asyncio.sleep(0.02)
                    yield _audio_chunk(b"ok")
                finally:
                    in_flight -= 1

            return _gen()

        fake_client = _make_fake_genai_client(generate_content_stream=_fake_stream)
        service = GeminiTextToSpeech(genai_client=fake_client, max_concurrent_clauses=DEFAULT_MAX_CONCURRENT_CLAUSES)

        async def _deltas() -> AsyncIterator[str]:
            for idx in range(5):
                yield f"Sentence number {idx}. "

        chunks = [c async for c in service.synthesize_stream(prompt="p", text_stream=_deltas(), voice_name="Kore")]
        assert len(chunks) == 5
        assert max_in_flight <= DEFAULT_MAX_CONCURRENT_CLAUSES

    async def test_synthesize_stream_propagates_clause_error_and_cancels_cleanly(self):
        async def _failing_stream(**kwargs):
            text = kwargs["contents"][0].parts[0].text
            if text == "Second.":
                raise RuntimeError("vertex quota exceeded")

            async def _gen():
                yield _audio_chunk(b"first-ok")

            return _gen()

        fake_client = _make_fake_genai_client(generate_content_stream=_failing_stream)
        service = GeminiTextToSpeech(genai_client=fake_client)

        async def _deltas() -> AsyncIterator[str]:
            yield "First. "
            yield "Second."

        received: list[bytes] = []
        with pytest.raises(RuntimeError, match="vertex quota exceeded"):
            async for chunk in service.synthesize_stream(prompt="p", text_stream=_deltas(), voice_name="Kore"):
                received.append(chunk)
        assert received == [b"first-ok"]

    async def test_synthesize_async_routes_custom_voice_id_to_voice_field(self):
        fake_client = _make_fake_genai_client(generate_content=lambda **_kw: _audio_chunk(b"pcm"))
        service = GeminiTextToSpeech(genai_client=fake_client)

        audio = await service.synthesize_async(
            prompt="Speak naturally",
            text="I think the lines cross once.",
            voice_name="voice_custom_ash_01",
        )
        assert audio == b"pcm"
        config = fake_client.aio.models.generate_content.call_args.kwargs["config"]
        assert config.speech_config.voice_config.voice == "voice_custom_ash_01"
        assert config.speech_config.voice_config.prebuilt_voice_config is None

    async def test_synthesize_stream_supports_custom_model_override(self):
        captured: list[str] = []

        async def _fake_stream(**kwargs):
            captured.append(kwargs["model"])

            async def _gen():
                yield _audio_chunk(b"pcm")

            return _gen()

        fake_client = _make_fake_genai_client(generate_content_stream=_fake_stream)
        service = GeminiTextToSpeech(genai_client=fake_client)

        async def _deltas() -> AsyncIterator[str]:
            yield "Check the slope."

        chunks = [
            c
            async for c in service.synthesize_stream(
                prompt="p",
                text_stream=_deltas(),
                voice_name="Kore",
                model_name="gemini-3.8-flash-tts",
            )
        ]
        assert chunks == [b"pcm"]
        assert captured == ["gemini-3.8-flash-tts"]

    def test_get_text_to_speech_service_prefers_app_state(self):
        app_tts = GeminiTextToSpeech(genai_client=_make_fake_genai_client())
        request_with_state = cast(
            Request, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(tts_service=app_tts)))
        )
        assert deps.get_text_to_speech_service(request_with_state) is app_tts

        request_without_state = cast(Request, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())))
        assert deps.get_text_to_speech_service(request_without_state) is deps.text_to_speech_service
