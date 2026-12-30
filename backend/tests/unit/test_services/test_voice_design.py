"""Unit tests for custom voice persona models, repository methods, and Voice Design service."""

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.protocols import VoiceDesigner
from app.models.agent import Agent, AgentPersonality, VoicePitch, VoiceType
from app.models.scenario import Scenario
from app.services.database.agent import AgentRepository
from app.services.database.exceptions import DuplicateEntityError
from app.services.database.params import AgentVoiceCreateData
from app.services.voice_design import GeminiVoiceDesignService, VoiceDesignSpec, ensure_wav_bytes


@pytest.mark.unit
class TestAgentVoiceRepository:
    """Test AgentRepository CRUD and usage tracking for custom AgentVoice personas."""

    async def test_create_get_and_delete_custom_voice(self, db_session: AsyncSession):
        repo = AgentRepository(db_session)
        created = await repo.create_agent_voice(
            AgentVoiceCreateData(
                voice_name="voice_ash_001",
                display_name="Ash (8th Grader)",
                voice_type=VoiceType.PROMPTED,
                prompt="Confident 13-year-old boy with a clear American accent.",
                base_voice="Puck",
                gender="male",
                pitch=VoicePitch.MEDIUM,
                accent="American",
                live_fallback_voice_name="Puck",
            )
        )
        assert created.id is not None
        assert created.voice_name == "voice_ash_001"
        assert created.display_name == "Ash (8th Grader)"
        assert created.voice_type == VoiceType.PROMPTED.value
        assert created.prompt == "Confident 13-year-old boy with a clear American accent."
        assert created.base_voice == "Puck"
        assert created.pitch == VoicePitch.MEDIUM.value
        assert created.live_fallback_voice_name == "Puck"

        fetched = await repo.get_agent_voice(created.id)
        assert fetched is not None
        assert fetched.voice_name == "voice_ash_001"

        assert await repo.count_agents_using_voice(created.id) == 0
        assert await repo.delete_agent_voice(created.id) is True
        assert await repo.get_agent_voice(created.id) is None
        assert await repo.delete_agent_voice(created.id) is False

    async def test_create_agent_voice_rejects_duplicate_voice_name(self, db_session: AsyncSession):
        repo = AgentRepository(db_session)
        data = AgentVoiceCreateData(voice_name="voice_dup_001", display_name="First", voice_type=VoiceType.PROMPTED)
        await repo.create_agent_voice(data)
        with pytest.raises(DuplicateEntityError):
            await repo.create_agent_voice(data)

    async def test_count_agents_using_voice_counts_assigned_agents(self, db_session: AsyncSession):
        repo = AgentRepository(db_session)
        voice = await repo.create_agent_voice(
            AgentVoiceCreateData(voice_name="voice_used_001", display_name="Used", voice_type=VoiceType.PROMPTED)
        )
        scenario = Scenario(
            name="Slope Lesson",
            description="Desc",
            overview="Overview",
            system_instructions="Instructions",
            initial_prompt="Hi",
            teaching_objectives="Obj",
        )
        personality = AgentPersonality(name="Curious", personality_description="Curious 8th grade student.")
        db_session.add(scenario)
        db_session.add(personality)
        await db_session.flush()

        agent = Agent(
            id="agent_voice_count_test",
            name="Ash",
            scenario_id=scenario.id,
            agent_personality_id=personality.id,
            voice_id=voice.id,
        )
        db_session.add(agent)
        await db_session.flush()

        assert voice.id is not None
        assert await repo.count_agents_using_voice(voice.id) == 1


@pytest.mark.unit
class TestGeminiVoiceDesignService:
    """Test Vertex AI Voices API wrapper for designing, remixing, and deleting custom voices."""

    async def test_create_prompted_voice_passes_store_and_metadata(self):
        sample_b64 = base64.b64encode(b"RIFF\x00\x00\x00\x00WAVEfmt ").decode("ascii")
        fake_voices = MagicMock()
        fake_voices.create = AsyncMock(
            return_value=SimpleNamespace(
                id="voice_custom_123",
                sample_audio=SimpleNamespace(data=sample_b64, mime_type="audio/wav"),
            )
        )
        fake_client = MagicMock(aio=MagicMock(voices=fake_voices))

        service = GeminiVoiceDesignService(genai_client=fake_client)
        assert isinstance(service, VoiceDesigner)

        result = await service.create_prompted_voice(
            VoiceDesignSpec(
                display_name="Sage (8th Grader)",
                prompt="Thoughtful 13-year-old girl, clear American accent, curious tone.",
                base_voice="Aoede",
                gender="female",
                pitch=VoicePitch.HIGH,
                accent="American",
            )
        )

        assert result.voice_id == "voice_custom_123"
        assert result.sample_audio_base64 == sample_b64
        assert result.sample_audio_mime_type == "audio/wav"

        call = fake_voices.create.call_args
        assert call.kwargs["store"] is True
        voice_payload = call.kwargs["voice"]
        assert "model" not in voice_payload
        assert voice_payload["type"] == "prompted"
        assert voice_payload["display_name"] == "Sage (8th Grader)"
        assert voice_payload["prompted"] == {
            "input": "Thoughtful 13-year-old girl, clear American accent, curious tone.",
            "base_voice": "Aoede",
        }
        assert voice_payload["gender"] == "female"
        assert voice_payload["pitch"] == "high"
        assert voice_payload["accent"] == "American"

    async def test_create_prompted_voice_raises_when_api_omits_voice_id(self):
        fake_voices = MagicMock()
        fake_voices.create = AsyncMock(return_value=SimpleNamespace(id=None, sample_audio=None))
        service = GeminiVoiceDesignService(genai_client=MagicMock(aio=MagicMock(voices=fake_voices)))

        with pytest.raises(RuntimeError, match="voice ID"):
            await service.create_prompted_voice(
                VoiceDesignSpec(display_name="Broken", prompt="A curious middle school student voice.")
            )

    async def test_delete_voice_invokes_async_voices_delete(self):
        fake_voices = MagicMock()
        fake_voices.delete = AsyncMock(return_value=SimpleNamespace())
        service = GeminiVoiceDesignService(genai_client=MagicMock(aio=MagicMock(voices=fake_voices)))

        await service.delete_voice("voice_custom_123")
        fake_voices.delete.assert_awaited_once_with(id="voice_custom_123")

    def test_ensure_wav_bytes_preserves_wav_and_wraps_raw_pcm(self):
        existing_wav = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 28
        assert ensure_wav_bytes(existing_wav) == existing_wav

        raw_pcm = b"\x01\x02\x03\x04"
        wrapped = ensure_wav_bytes(raw_pcm, sample_rate=24000)
        assert wrapped[:4] == b"RIFF"
        assert wrapped[8:12] == b"WAVE"
        assert wrapped[44:] == raw_pcm
        assert len(wrapped) == 44 + len(raw_pcm)
