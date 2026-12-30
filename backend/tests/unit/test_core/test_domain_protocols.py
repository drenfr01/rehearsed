"""Unit tests for core domain dataclasses, protocols, subject hashing, and artifact DI."""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from google.adk.artifacts import InMemoryArtifactService

from app.api.v1 import deps
from app.core.config import Environment, compute_research_subject_id, settings
from app.core.domain import TurnRequest, TurnStreamEvent, TurnStreamEventType, WhiteboardContext
from app.core.protocols import TextToSpeech
from app.services.gemini_text_to_speech import GeminiTextToSpeech


@pytest.mark.unit
def test_domain_dataclasses_are_frozen_and_typed():
    """Domain turn and whiteboard structures carry defaults and reject mutation."""
    wb = WhiteboardContext(base_version=2, narrated_board="1/2 strip")
    req = TurnRequest(run_id="run-1", user_id=7, scenario_id=3, turn_id="turn-1", teacher_text="Hi", whiteboard=wb)
    event = TurnStreamEvent(type=TurnStreamEventType.STUDENT_TEXT_DELTA, turn_id="turn-1", payload={"delta": "Hello"})

    assert req.whiteboard is wb
    assert event.type == TurnStreamEventType.STUDENT_TEXT_DELTA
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
def test_compute_research_subject_id_is_decoupled_from_jwt_secret(monkeypatch):
    """Subject pseudonyms must not depend on JWT_SECRET_KEY rotation."""
    monkeypatch.setattr(settings, "ENVIRONMENT", Environment.TEST)
    monkeypatch.setattr(settings, "RESEARCH_SUBJECT_SALT", "")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "jwt-secret-one-at-least-32-bytes!!")
    subj_before = compute_research_subject_id(42)

    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "jwt-secret-two-at-least-32-bytes!!")
    subj_after = compute_research_subject_id(42)

    assert subj_before == subj_after


@pytest.mark.unit
@pytest.mark.parametrize("env", [Environment.STAGING, Environment.PRODUCTION])
def test_compute_research_subject_id_fails_closed_without_salt_in_deployed_envs(monkeypatch, env: Environment):
    """Staging and production must fail fast if RESEARCH_SUBJECT_SALT is unset."""
    monkeypatch.setattr(settings, "ENVIRONMENT", env)
    monkeypatch.setattr(settings, "RESEARCH_SUBJECT_SALT", "")

    with pytest.raises(RuntimeError, match="RESEARCH_SUBJECT_SALT"):
        compute_research_subject_id(42)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_gemini_tts_satisfies_text_to_speech_protocol():
    """GeminiTextToSpeech implements TextToSpeech synthesize and synthesize_stream contracts."""

    async def _fake_stream(**_kwargs):
        async def _responses():
            part = SimpleNamespace(inline_data=SimpleNamespace(data=b"pcm-chunk"))
            yield SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))])

        return _responses()

    fake_models = MagicMock()
    fake_models.generate_content_stream = AsyncMock(side_effect=_fake_stream)
    tts = GeminiTextToSpeech(genai_client=MagicMock(aio=MagicMock(models=fake_models)))
    assert isinstance(tts, TextToSpeech)

    tts.synthesize_async = AsyncMock(return_value=b"pcm-bytes")  # type: ignore[method-assign]
    audio = await tts.synthesize(prompt="cheerful", text="Hello class", voice_name="Aoede")
    assert audio == b"pcm-bytes"

    async def _text_chunks() -> AsyncIterator[str]:
        yield "Hello "
        yield "class"

    streamed = [
        chunk
        async for chunk in tts.synthesize_stream(prompt="cheerful", text_stream=_text_chunks(), voice_name="Aoede")
    ]
    assert streamed == [b"pcm-chunk"]
    fake_models.generate_content_stream.assert_awaited_once()

    async def _empty_chunks() -> AsyncIterator[str]:
        yield "   "

    empty = [
        chunk
        async for chunk in tts.synthesize_stream(prompt="cheerful", text_stream=_empty_chunks(), voice_name="Aoede")
    ]
    assert empty == []
    assert fake_models.generate_content_stream.await_count == 1


@pytest.mark.unit
def test_get_artifact_service_returns_in_memory_in_test_env():
    """Test environment resolves InMemoryArtifactService on app.state without module globals."""
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    service = deps.get_artifact_service(request)  # type: ignore[arg-type]
    assert isinstance(service, InMemoryArtifactService)
    assert request.app.state.artifact_service is service
    assert deps.get_artifact_service(request) is service  # type: ignore[arg-type]
