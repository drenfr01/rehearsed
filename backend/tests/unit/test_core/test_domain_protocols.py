"""Unit tests for core domain dataclasses, protocols, subject hashing, and artifact DI."""

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import pytest
from google.adk.artifacts import InMemoryArtifactService

from app.api.v1 import deps
from app.core.config import compute_research_subject_id
from app.core.domain import TurnRequest, TurnStreamEvent, WhiteboardContext
from app.core.protocols import TextToSpeech
from app.services.gemini_text_to_speech import GeminiTextToSpeech


@pytest.mark.unit
def test_domain_dataclasses_are_frozen_and_typed():
    """Domain turn and whiteboard structures carry defaults and reject mutation."""
    wb = WhiteboardContext(base_version=2, narrated_board="1/2 strip")
    req = TurnRequest(run_id="run-1", user_id=7, scenario_id=3, turn_id="turn-1", teacher_text="Hi", whiteboard=wb)
    event = TurnStreamEvent(type="student_text_delta", turn_id="turn-1", payload={"delta": "Hello"})

    assert req.whiteboard is wb
    assert event.type == "student_text_delta"
    with pytest.raises(AttributeError):
        req.teacher_text = "changed"  # type: ignore[misc]


@pytest.mark.unit
def test_compute_research_subject_id_is_deterministic_and_opaque():
    """Research subject IDs are stable hashes that differ per user and never expose raw IDs."""
    subj_1a = compute_research_subject_id(42)
    subj_1b = compute_research_subject_id(42)
    subj_2 = compute_research_subject_id(43)

    assert subj_1a == subj_1b
    assert subj_1a != subj_2
    assert subj_1a != "42"
    assert len(subj_1a) >= 16


@pytest.mark.unit
@pytest.mark.asyncio
async def test_gemini_tts_satisfies_text_to_speech_protocol():
    """GeminiTextToSpeech implements TextToSpeech synthesize and synthesize_stream contracts."""
    tts = GeminiTextToSpeech()
    assert isinstance(tts, TextToSpeech)

    tts.synthesize_async = AsyncMock(return_value=b"mp3-bytes")  # type: ignore[method-assign]
    audio = await tts.synthesize(prompt="cheerful", text="Hello class", voice_name="Aoede")
    assert audio == b"mp3-bytes"

    async def _fake_streaming(requests):
        async for _req in requests:
            pass

        async def _responses():
            yield MagicMock(audio_content=b"pcm-chunk")

        return _responses()

    fake_async_client = MagicMock()
    fake_async_client.streaming_synthesize = AsyncMock(side_effect=_fake_streaming)
    tts._async_client = fake_async_client

    async def _text_chunks() -> AsyncIterator[str]:
        yield "Hello "
        yield "class"

    streamed = [
        chunk
        async for chunk in tts.synthesize_stream(prompt="cheerful", text_stream=_text_chunks(), voice_name="Aoede")
    ]
    assert streamed == [b"pcm-chunk"]
    fake_async_client.streaming_synthesize.assert_awaited_once()

    async def _empty_chunks() -> AsyncIterator[str]:
        yield "   "

    empty = [
        chunk
        async for chunk in tts.synthesize_stream(prompt="cheerful", text_stream=_empty_chunks(), voice_name="Aoede")
    ]
    assert empty == []
    assert fake_async_client.streaming_synthesize.await_count == 1


@pytest.mark.unit
def test_get_artifact_service_returns_in_memory_in_test_env():
    """Test environment resolves InMemoryArtifactService without GCS credentials."""
    deps._artifact_service = None
    service = deps.get_artifact_service()
    assert isinstance(service, InMemoryArtifactService)
