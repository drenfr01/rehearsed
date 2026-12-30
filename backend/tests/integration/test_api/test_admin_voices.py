"""Integration tests for admin custom voice persona CRUD, audition preview, and authZ."""

import base64
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import get_text_to_speech_service, get_voice_designer_service
from app.main import app
from app.models.agent import Agent, AgentPersonality, AgentVoice, VoicePitch, VoiceType
from app.services.voice_design import DesignedVoiceResult
from tests.integration.test_api.helpers import create_agent_voice, create_scenario, unique_id


def _make_fake_voice_designer(voice_id: str = "voice_ash_test_1") -> MagicMock:
    sample_b64 = base64.b64encode(b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 28).decode("ascii")
    designer = MagicMock()
    designer.create_prompted_voice = AsyncMock(
        return_value=DesignedVoiceResult(
            voice_id=voice_id,
            sample_audio_base64=sample_b64,
            sample_audio_mime_type="audio/wav",
        )
    )
    designer.delete_voice = AsyncMock(return_value=None)
    return designer


def _make_fake_tts(audio_bytes: bytes = b"\x01\x02\x03\x04") -> MagicMock:
    tts = MagicMock()
    tts.synthesize = AsyncMock(return_value=audio_bytes)
    return tts


@pytest.mark.integration
class TestAdminVoicesAPI:
    """Verify admin custom Voice Design lifecycle, preview, and access controls."""

    async def test_voices_endpoints_require_admin(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
    ):
        assert (await async_client.get("/api/v1/admin/voices")).status_code == 401
        assert (await async_client.get("/api/v1/admin/voices", headers=authenticated_headers)).status_code == 403
        assert (
            await async_client.post(
                "/api/v1/admin/voices",
                headers=authenticated_headers,
                json={"display_name": "Ash", "prompt": "Confident 13-year-old boy."},
            )
        ).status_code == 403

    async def test_create_list_preview_and_delete_custom_voice(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        authenticated_headers: dict,
        db_session: AsyncSession,
    ):
        await create_agent_voice(db_session, "Puck")
        fake_designer = _make_fake_voice_designer("voice_ash_persona_42")
        fake_tts = _make_fake_tts(b"\x10\x20\x30\x40")

        app.dependency_overrides[get_voice_designer_service] = lambda: fake_designer
        app.dependency_overrides[get_text_to_speech_service] = lambda: fake_tts
        try:
            create_resp = await async_client.post(
                "/api/v1/admin/voices",
                headers=admin_headers,
                json={
                    "display_name": "Ash (8th Grader)",
                    "prompt": "Confident 13-year-old boy, clear American accent, casual tone.",
                    "base_voice": "Puck",
                    "gender": "male",
                    "pitch": VoicePitch.MEDIUM.value,
                    "accent": "American",
                    "live_fallback_voice_name": "Puck",
                },
            )
            assert create_resp.status_code == 200
            created = create_resp.json()
            assert created["voice_name"] == "voice_ash_persona_42"
            assert created["display_name"] == "Ash (8th Grader)"
            assert created["voice_type"] == VoiceType.PROMPTED.value
            assert created["base_voice"] == "Puck"
            assert created["live_fallback_voice_name"] == "Puck"
            assert created["sample_audio_mime_type"] == "audio/wav"
            assert created["sample_audio_base64"]

            list_resp = await async_client.get("/api/v1/admin/voices", headers=admin_headers)
            assert list_resp.status_code == 200
            voice_names = {v["voice_name"]: v for v in list_resp.json()}
            assert "voice_ash_persona_42" in voice_names
            assert voice_names["voice_ash_persona_42"]["display_name"] == "Ash (8th Grader)"

            user_list_resp = await async_client.get(
                "/api/v1/user-content/agent-voices",
                headers=authenticated_headers,
            )
            assert user_list_resp.status_code == 200
            user_voices = {v["voice_name"]: v for v in user_list_resp.json()}
            assert user_voices["voice_ash_persona_42"]["display_name"] == "Ash (8th Grader)"
            assert user_voices["voice_ash_persona_42"]["voice_type"] == VoiceType.PROMPTED.value

            preview_resp = await async_client.post(
                f"/api/v1/admin/voices/{created['id']}/preview",
                headers=admin_headers,
                json={"text": "Wait, does the slope have to be negative?"},
            )
            assert preview_resp.status_code == 200
            preview_data = preview_resp.json()
            assert preview_data["mime_type"] == "audio/wav"
            decoded = base64.b64decode(preview_data["audio_base64"])
            assert decoded[:4] == b"RIFF"
            assert decoded[8:12] == b"WAVE"
            fake_tts.synthesize.assert_awaited_once()
            assert fake_tts.synthesize.call_args.kwargs["voice_name"] == "voice_ash_persona_42"
            assert fake_tts.synthesize.call_args.kwargs["prompt"] == ""

            delete_resp = await async_client.delete(
                f"/api/v1/admin/voices/{created['id']}",
                headers=admin_headers,
            )
            assert delete_resp.status_code == 200
            fake_designer.delete_voice.assert_awaited_once_with("voice_ash_persona_42")
        finally:
            app.dependency_overrides.pop(get_voice_designer_service, None)
            app.dependency_overrides.pop(get_text_to_speech_service, None)

    async def test_create_rejects_invalid_live_fallback(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
    ):
        fake_designer = _make_fake_voice_designer()
        app.dependency_overrides[get_voice_designer_service] = lambda: fake_designer
        try:
            resp = await async_client.post(
                "/api/v1/admin/voices",
                headers=admin_headers,
                json={
                    "display_name": "Bad Fallback",
                    "prompt": "A curious 8th grade student speaking clearly.",
                    "live_fallback_voice_name": "NonExistentVoice",
                },
            )
            assert resp.status_code == 400
            fake_designer.create_prompted_voice.assert_not_awaited()
        finally:
            app.dependency_overrides.pop(get_voice_designer_service, None)

    async def test_delete_blocks_prebuilt_and_in_use_voices(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        db_session: AsyncSession,
    ):
        prebuilt = await create_agent_voice(db_session, unique_id("Prebuilt"))
        custom = AgentVoice(
            voice_name=f"voice_{unique_id('inuse')}",
            display_name="In-Use Custom",
            voice_type=VoiceType.PROMPTED.value,
            prompt="Curious 8th grader.",
        )
        db_session.add(custom)
        await db_session.flush()

        scenario = await create_scenario(db_session, unique_id("VoiceScenario"))
        personality = AgentPersonality(name=unique_id("Pers"), personality_description="Curious student persona.")
        db_session.add(personality)
        await db_session.flush()

        agent = Agent(
            id=unique_id("agent"),
            name="Ash",
            scenario_id=scenario.id,
            agent_personality_id=personality.id,
            voice_id=custom.id,
        )
        db_session.add(agent)
        await db_session.commit()

        fake_designer = _make_fake_voice_designer()
        app.dependency_overrides[get_voice_designer_service] = lambda: fake_designer
        try:
            prebuilt_resp = await async_client.delete(
                f"/api/v1/admin/voices/{prebuilt.id}",
                headers=admin_headers,
            )
            assert prebuilt_resp.status_code == 400

            in_use_resp = await async_client.delete(
                f"/api/v1/admin/voices/{custom.id}",
                headers=admin_headers,
            )
            assert in_use_resp.status_code == 409
            fake_designer.delete_voice.assert_not_awaited()
        finally:
            app.dependency_overrides.pop(get_voice_designer_service, None)
