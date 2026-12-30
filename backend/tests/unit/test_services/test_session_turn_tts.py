"""Unit tests for session_turn streaming TTS speaker prompt handling."""

import asyncio
from types import SimpleNamespace

import pytest

from app.core.domain import TurnStreamEventType
from app.services.session_turn import (
    _TTS_VOICE_PROMPT,
    _ReplayCapture,
    _StreamingTtsCoordinator,
    _TtsCoordinatorOptions,
)


def _make_coordinator(captured_prompts: list[str]) -> _StreamingTtsCoordinator:
    """Build a ``_StreamingTtsCoordinator`` recording prompts sent to ``synthesize_stream``."""

    async def _fake_stream(*, prompt: str, text_stream, voice_name: str, model_name: str | None = None):
        _ = (voice_name, model_name)
        captured_prompts.append(prompt)
        async for _ in text_stream:
            pass
        yield b"\x01\x02"

    tts_service = SimpleNamespace(synthesize_stream=_fake_stream)
    return _StreamingTtsCoordinator(
        tts_service=tts_service,  # type: ignore[arg-type]
        options=_TtsCoordinatorOptions(turn_id="turn-1", turn_start=0.0, enabled=True),
        out_queue=asyncio.Queue(),
        capture=_ReplayCapture(),
    )


@pytest.mark.unit
class TestStreamingTtsPromptSelection:
    """Ensure custom Voice Design personas omit the generic style prompt that overrides accents."""

    async def test_custom_voice_omits_default_style_prompt(self):
        captured: list[str] = []
        coord = _make_coordinator(captured)
        coord.configure_speaker(student_id="student_3_riven", voice_name="voice_27f53d4d-4605-4e28-b11e-32aeb80c64fe")
        coord.feed("I just looked at the picture.")
        await coord.finish()

        assert captured == [""]
        event = await coord._out_queue.get()
        assert event.type == TurnStreamEventType.STUDENT_AUDIO_CHUNK

    async def test_prebuilt_voice_keeps_default_style_prompt(self):
        captured: list[str] = []
        coord = _make_coordinator(captured)
        coord.configure_speaker(student_id="student_1_vex", voice_name="Pulcherrima")
        coord.feed("Three goes into twelve four times.")
        await coord.finish()

        assert captured == [_TTS_VOICE_PROMPT]
