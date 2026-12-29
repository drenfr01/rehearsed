"""Integration tests for chatbot API endpoints."""

import base64
import uuid
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scenario import Scenario
from app.models.session import Session as ChatSession
from app.models.user import User
from app.schemas.chat import ChatResponse, Message
from app.services.database import database_service
from app.utils.auth import create_access_token


async def _bind_session_scenario(db_session: AsyncSession, chat_session: ChatSession, scenario: Scenario) -> None:
    """Persist ``scenario`` on ``chat_session`` for per-session chatbot tests."""
    chat_session.scenario_id = scenario.id
    db_session.add(chat_session)
    await db_session.commit()


@pytest.mark.integration
@pytest.mark.asyncio
class TestChat:
    """Test chat endpoint."""

    async def test_chat_success(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Test successful chat request."""
        await _bind_session_scenario(db_session, test_chat_session, test_scenario)

        response = await async_client.post(
            "/api/v1/chatbot/chat",
            headers=authenticated_headers,
            json={
                "messages": [{"role": "user", "content": "Hello, this is a test message"}],
                "is_resumption": False,
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert "messages" in data
        assert len(data["messages"]) > 0
        assert data["messages"][0]["role"] == "assistant"

    async def test_chat_with_audio(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        test_scenario,
        mock_langgraph_agent,
        mock_speech_to_text_service,
        mock_text_to_speech_service,
    ):
        """Test chat request with audio transcription."""
        await _bind_session_scenario(db_session, test_chat_session, test_scenario)

        # Create fake audio bytes and encode to base64
        fake_audio = b"fake audio content"
        audio_base64 = base64.b64encode(fake_audio).decode("utf-8")

        # Mock the transcribe_audio to return transcribed text
        mock_speech_to_text_service.transcribe_audio = AsyncMock(return_value="transcribed text from audio")

        response = await async_client.post(
            "/api/v1/chatbot/chat",
            headers=authenticated_headers,
            json={
                "messages": [],
                "is_resumption": False,
                "audio_base64": audio_base64,
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert "messages" in data
        assert data.get("transcribed_text") == "transcribed text from audio"

    async def test_chat_resumption(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Test chat resumption request."""
        await _bind_session_scenario(db_session, test_chat_session, test_scenario)

        response = await async_client.post(
            "/api/v1/chatbot/chat",
            headers=authenticated_headers,
            json={
                "messages": [],
                "is_resumption": True,
                "resumption_text": "I want to resume the conversation",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert "messages" in data
        # Verify that get_resumption_response was called
        mock_langgraph_agent.get_resumption_response.assert_called_once()

    async def test_chat_invalid_audio_encoding(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Test chat request with invalid audio encoding."""
        await _bind_session_scenario(db_session, test_chat_session, test_scenario)

        response = await async_client.post(
            "/api/v1/chatbot/chat",
            headers=authenticated_headers,
            json={
                "messages": [{"role": "user", "content": "Test"}],
                "is_resumption": False,
                "audio_base64": "invalid base64!!!",
            },
        )
        assert response.status_code == 400
        assert "Invalid audio data encoding" in response.json()["detail"]

    async def test_chat_empty_transcription(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        test_scenario,
        mock_langgraph_agent,
        mock_speech_to_text_service,
        mock_text_to_speech_service,
    ):
        """Test chat request with audio that returns empty transcription."""
        await _bind_session_scenario(db_session, test_chat_session, test_scenario)

        # Create fake audio bytes and encode to base64
        fake_audio = b"fake audio content"
        audio_base64 = base64.b64encode(fake_audio).decode("utf-8")

        # Mock the transcribe_audio to return None (empty transcription)
        mock_speech_to_text_service.transcribe_audio = AsyncMock(return_value=None)

        response = await async_client.post(
            "/api/v1/chatbot/chat",
            headers=authenticated_headers,
            json={
                "messages": [],
                "is_resumption": False,
                "audio_base64": audio_base64,
            },
        )
        assert response.status_code == 400
        assert "Could not transcribe audio" in response.json()["detail"]

    async def test_chat_unauthorized(
        self,
        async_client: AsyncClient,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Test chat request without authentication."""
        response = await async_client.post(
            "/api/v1/chatbot/chat",
            json={
                "messages": [{"role": "user", "content": "Test"}],
                "is_resumption": False,
                "scenario_id": test_scenario.id,
            },
        )
        assert response.status_code == 401

    async def test_two_users_isolated_session_scenarios(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Interleaved set-current-by-id and chat stay isolated per session with no global RAM state."""
        assert not hasattr(database_service, "current_scenario")

        user_a = User(
            email=f"user-a-{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=User.hash_password("ValidPassword123!"),
            is_approved=True,
        )
        user_b = User(
            email=f"user-b-{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=User.hash_password("ValidPassword123!"),
            is_approved=True,
        )
        db_session.add_all([user_a, user_b])
        await db_session.commit()
        await db_session.refresh(user_a)
        await db_session.refresh(user_b)

        scenario_a = Scenario(
            name="Scenario A",
            description="A",
            overview="A",
            system_instructions="A",
            initial_prompt="Hi A",
            teaching_objectives="Obj A",
            owner_id=user_a.id,
        )
        scenario_b = Scenario(
            name="Scenario B",
            description="B",
            overview="B",
            system_instructions="B",
            initial_prompt="Hi B",
            teaching_objectives="Obj B",
            owner_id=user_b.id,
        )
        session_a = ChatSession(id=str(uuid.uuid4()), user_id=user_a.id, name="Session A")
        session_b = ChatSession(id=str(uuid.uuid4()), user_id=user_b.id, name="Session B")
        db_session.add_all([scenario_a, scenario_b, session_a, session_b])
        await db_session.commit()
        await db_session.refresh(scenario_a)
        await db_session.refresh(scenario_b)

        headers_a = {"Authorization": f"Bearer {create_access_token(session_a.id, token_type='session').access_token}"}
        headers_b = {"Authorization": f"Bearer {create_access_token(session_b.id, token_type='session').access_token}"}

        assert (
            await async_client.post(
                "/api/v1/scenario/set-current-by-id",
                headers=headers_a,
                json={"scenario_id": scenario_a.id},
            )
        ).status_code == 200
        assert (
            await async_client.post(
                "/api/v1/scenario/set-current-by-id",
                headers=headers_b,
                json={"scenario_id": scenario_b.id},
            )
        ).status_code == 200

        seen_scenarios: list[int] = []

        async def _capture_response(*args, **kwargs):
            seen_scenarios.append(kwargs["scenario_id"])
            return ChatResponse(messages=[Message(role="assistant", content="Ok")])

        mock_langgraph_agent.get_response = AsyncMock(side_effect=_capture_response)

        resp_a = await async_client.post(
            "/api/v1/chatbot/chat",
            headers=headers_a,
            json={"messages": [{"role": "user", "content": "Hello from A"}]},
        )
        resp_b = await async_client.post(
            "/api/v1/chatbot/chat",
            headers=headers_b,
            json={"messages": [{"role": "user", "content": "Hello from B"}]},
        )
        assert resp_a.status_code == 200
        assert resp_b.status_code == 200
        assert seen_scenarios == [scenario_a.id, scenario_b.id]


@pytest.mark.integration
@pytest.mark.asyncio
class TestChatStream:
    """Test streaming chat endpoint."""

    async def test_chat_stream_success(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Test successful streaming chat request."""
        await _bind_session_scenario(db_session, test_chat_session, test_scenario)

        response = await async_client.post(
            "/api/v1/chatbot/chat/stream",
            headers=authenticated_headers,
            json={
                "messages": [{"role": "user", "content": "Hello"}],
            },
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/event-stream; charset=utf-8"

        # Read the stream
        content = b""
        async for chunk in response.aiter_bytes():
            content += chunk

        # Verify we got some content
        assert len(content) > 0

    async def test_chat_stream_unauthorized(
        self,
        async_client: AsyncClient,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Test streaming chat request without authentication."""
        response = await async_client.post(
            "/api/v1/chatbot/chat/stream",
            json={
                "messages": [{"role": "user", "content": "Hello"}],
                "scenario_id": test_scenario.id,
            },
        )
        assert response.status_code == 401


@pytest.mark.integration
@pytest.mark.asyncio
class TestGetMessages:
    """Test get messages endpoint."""

    async def test_get_messages_success(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        test_scenario,
        mock_langgraph_agent,
    ):
        """Test successful get messages request."""
        await _bind_session_scenario(db_session, test_chat_session, test_scenario)

        response = await async_client.get(
            "/api/v1/chatbot/messages",
            headers=authenticated_headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert "messages" in data
        # Verify that get_chat_history was called
        mock_langgraph_agent.get_chat_history.assert_called_once()

    async def test_get_messages_unauthorized(
        self,
        async_client: AsyncClient,
        mock_langgraph_agent,
    ):
        """Test get messages request without authentication."""
        response = await async_client.get("/api/v1/chatbot/messages")
        assert response.status_code == 401


@pytest.mark.integration
@pytest.mark.asyncio
class TestClearChatHistory:
    """Test clear chat history endpoint."""

    async def test_clear_chat_history_success(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_chat_session,
        mock_langgraph_agent,
    ):
        """Test successful clear chat history request."""
        response = await async_client.delete(
            "/api/v1/chatbot/messages",
            headers=authenticated_headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert data["message"] == "Chat history cleared successfully"
        # Verify that clear_chat_history was called
        mock_langgraph_agent.clear_chat_history.assert_called_once()

    async def test_clear_chat_history_unauthorized(
        self,
        async_client: AsyncClient,
        mock_langgraph_agent,
    ):
        """Test clear chat history request without authentication."""
        response = await async_client.delete("/api/v1/chatbot/messages")
        assert response.status_code == 401


@pytest.mark.integration
@pytest.mark.asyncio
class TestFeedbackPolling:
    """Test GET /api/v1/chatbot/feedback/{feedback_id} endpoint."""

    async def test_feedback_pending_ready_failed_and_not_found(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_chat_session,
    ):
        """Feedback polling returns pending, ready, failed payloads and 404 when missing."""
        from app.services.feedback_cache import feedback_cache

        missing = await async_client.get(
            "/api/v1/chatbot/feedback/missing-id",
            headers=authenticated_headers,
        )
        assert missing.status_code == 404

        feedback_cache.put_pending("fb-pending", test_chat_session.id, 1, [])
        pending = await async_client.get(
            "/api/v1/chatbot/feedback/fb-pending",
            headers=authenticated_headers,
        )
        assert pending.status_code == 200
        assert pending.json()["status"] == "pending"

        feedback_cache.put_ready("fb-ready", test_chat_session.id, ["Great question!"])
        ready = await async_client.get(
            "/api/v1/chatbot/feedback/fb-ready",
            headers=authenticated_headers,
        )
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"
        assert ready.json()["feedback"] == ["Great question!"]

        feedback_cache.put_failed("fb-failed", test_chat_session.id, "timeout")
        failed = await async_client.get(
            "/api/v1/chatbot/feedback/fb-failed",
            headers=authenticated_headers,
        )
        assert failed.status_code == 200
        assert failed.json()["status"] == "failed"

    async def test_feedback_wrong_session_forbidden(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
    ):
        """Polling another session's feedback entry returns 403."""
        from app.services.feedback_cache import feedback_cache

        feedback_cache.put_ready("fb-other-sess", "different-session-id", ["Secret"])
        resp = await async_client.get(
            "/api/v1/chatbot/feedback/fb-other-sess",
            headers=authenticated_headers,
        )
        assert resp.status_code == 403


@pytest.mark.integration
@pytest.mark.asyncio
class TestChatbotErrorPaths:
    """Cover background TTS scheduling and error handling branches."""

    async def test_chat_schedules_background_tts_prewarm(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        test_scenario,
        test_agent,
        test_agent_personality,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Student response with audio_id and voice schedules background TTS prewarm."""
        from app.models.agent import AgentVoice
        from app.schemas.chat import ChatResponse, Message
        from app.schemas.graph import StudentResponse
        from app.services.tts_audio_cache import tts_audio_cache

        await _bind_session_scenario(db_session, test_chat_session, test_scenario)
        test_agent.voice = AgentVoice(voice_name="Aoede")

        student_resp = StudentResponse(
            student_response="I think 1/2 equals 2/4!",
            student_details=test_agent,
            student_personality=test_agent_personality,
            audio_id="audio-prewarm-1",
            audio_base64="",
        )
        mock_langgraph_agent.get_response = AsyncMock(
            return_value=ChatResponse(
                messages=[Message(role="assistant", content="I think 1/2 equals 2/4!")],
                student_responses=[student_resp],
            )
        )

        response = await async_client.post(
            "/api/v1/chatbot/chat",
            headers=authenticated_headers,
            json={"messages": [{"role": "user", "content": "What do you think?"}]},
        )
        assert response.status_code == 200
        mock_text_to_speech_service.synthesize_async.assert_awaited_once()
        entry = tts_audio_cache.get("audio-prewarm-1")
        assert entry is not None
        assert entry.status == "ready"
        assert entry.audio_bytes == b"fake audio bytes"

    async def test_get_messages_when_no_current_scenario_returns_400(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_chat_session: ChatSession,
        mock_langgraph_agent,
    ):
        """Missing scenario on the caller's session returns 400 from GET /messages."""
        assert test_chat_session.scenario_id is None
        resp = await async_client.get("/api/v1/chatbot/messages", headers=authenticated_headers)
        assert resp.status_code == 400

    async def test_clear_chat_history_error_returns_500(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        mock_langgraph_agent,
    ):
        """Backend failure in clear_chat_history returns 500."""
        mock_langgraph_agent.clear_chat_history = AsyncMock(side_effect=RuntimeError("boom"))
        resp = await async_client.delete("/api/v1/chatbot/messages", headers=authenticated_headers)
        assert resp.status_code == 500

    async def test_chat_stream_error_emits_error_event(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Exception inside stream generator emits done=True SSE event with error message."""
        await _bind_session_scenario(db_session, test_chat_session, test_scenario)

        async def failing_stream(*args, **kwargs):
            raise RuntimeError("stream boom")
            yield ""  # pragma: no cover

        mock_langgraph_agent.get_stream_response = failing_stream
        resp = await async_client.post(
            "/api/v1/chatbot/chat/stream",
            headers=authenticated_headers,
            json={"messages": [{"role": "user", "content": "Hi"}]},
        )
        assert resp.status_code == 200
        assert "stream boom" in resp.text

    async def test_chat_stream_passes_current_scenario_id(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Authorized POST /chat/stream streams chunks and passes current_scenario.id."""
        await _bind_session_scenario(db_session, test_chat_session, test_scenario)
        captured_kwargs: dict = {}

        async def ok_stream(*args, **kwargs):
            captured_kwargs.update(kwargs)
            yield "Hello "
            yield "teacher!"

        mock_langgraph_agent.get_stream_response = ok_stream
        resp = await async_client.post(
            "/api/v1/chatbot/chat/stream",
            headers=authenticated_headers,
            json={"messages": [{"role": "user", "content": "Hi"}]},
        )
        assert resp.status_code == 200
        assert "Hello " in resp.text
        assert "teacher!" in resp.text
        assert captured_kwargs["scenario_id"] == test_scenario.id

    async def test_chatbot_endpoints_reject_other_users_private_scenario(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_chat_session: ChatSession,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Chat, stream, and messages return 403 if current scenario belongs to another user."""
        from tests.integration.test_api.helpers import create_scenario, create_user_with_headers

        other, _ = await create_user_with_headers(db_session, "other-chat")
        private_s = await create_scenario(db_session, "Other User Private", owner_id=other.id)

        await _bind_session_scenario(db_session, test_chat_session, private_s)

        chat_resp = await async_client.post(
            "/api/v1/chatbot/chat",
            headers=authenticated_headers,
            json={"messages": [{"role": "user", "content": "Hello"}]},
        )
        assert chat_resp.status_code == 403

        stream_resp = await async_client.post(
            "/api/v1/chatbot/chat/stream",
            headers=authenticated_headers,
            json={"messages": [{"role": "user", "content": "Hello"}]},
        )
        assert stream_resp.status_code == 403

        msg_resp = await async_client.get(
            "/api/v1/chatbot/messages",
            headers=authenticated_headers,
        )
        assert msg_resp.status_code == 403
