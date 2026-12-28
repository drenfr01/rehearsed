"""Integration tests for chatbot API endpoints."""

import base64
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient


@pytest.mark.integration
@pytest.mark.asyncio
class TestChat:
    """Test chat endpoint."""

    async def test_chat_success(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Test successful chat request."""
        # Set the current scenario
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)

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
        test_scenario,
        mock_langgraph_agent,
        mock_speech_to_text_service,
        mock_text_to_speech_service,
    ):
        """Test chat request with audio transcription."""
        # Set the current scenario
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)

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
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Test chat resumption request."""
        # Set the current scenario
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)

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
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Test chat request with invalid audio encoding."""
        # Set the current scenario
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)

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
        test_scenario,
        mock_langgraph_agent,
        mock_speech_to_text_service,
        mock_text_to_speech_service,
    ):
        """Test chat request with audio that returns empty transcription."""
        # Set the current scenario
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)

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
        # Set the current scenario
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)

        response = await async_client.post(
            "/api/v1/chatbot/chat",
            json={
                "messages": [{"role": "user", "content": "Test"}],
                "is_resumption": False,
            },
        )
        assert response.status_code == 401


@pytest.mark.integration
@pytest.mark.asyncio
class TestChatStream:
    """Test streaming chat endpoint."""

    async def test_chat_stream_success(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Test successful streaming chat request."""
        # Set the current scenario
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)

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
        # Set the current scenario
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)

        response = await async_client.post(
            "/api/v1/chatbot/chat/stream",
            json={
                "messages": [{"role": "user", "content": "Hello"}],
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
        test_chat_session,
        test_scenario,
        mock_langgraph_agent,
    ):
        """Test successful get messages request."""
        # Set the current scenario
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)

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
        from app.services.database import database_service
        from app.services.tts_audio_cache import tts_audio_cache

        database_service.scenarios.set_scenario(test_scenario.id)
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
        mock_langgraph_agent,
    ):
        """Missing current scenario returns 400 from GET /messages."""
        from app.services.database import database_service

        database_service.scenarios.current_scenario = None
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
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Exception inside stream generator emits done=True SSE event with error message."""
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)

        async def failing_stream(*args, **kwargs):
            raise RuntimeError("stream boom")
            yield ""  # pragma: no cover

        mock_langgraph_agent.get_stream_response = failing_stream
        try:
            resp = await async_client.post(
                "/api/v1/chatbot/chat/stream",
                headers=authenticated_headers,
                json={"messages": [{"role": "user", "content": "Hi"}]},
            )
            assert resp.status_code == 200
            assert "stream boom" in resp.text
        finally:
            database_service.scenarios.current_scenario = None

    async def test_chat_stream_passes_current_scenario_id(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_scenario,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Authorized POST /chat/stream streams chunks and passes current_scenario.id."""
        from app.services.database import database_service

        database_service.scenarios.set_scenario(test_scenario.id)
        captured_kwargs: dict = {}

        async def ok_stream(*args, **kwargs):
            captured_kwargs.update(kwargs)
            yield "Hello "
            yield "teacher!"

        mock_langgraph_agent.get_stream_response = ok_stream
        try:
            resp = await async_client.post(
                "/api/v1/chatbot/chat/stream",
                headers=authenticated_headers,
                json={"messages": [{"role": "user", "content": "Hi"}]},
            )
            assert resp.status_code == 200
            assert "Hello " in resp.text
            assert "teacher!" in resp.text
            assert captured_kwargs["scenario_id"] == test_scenario.id
        finally:
            database_service.scenarios.current_scenario = None

    async def test_chatbot_endpoints_reject_other_users_private_scenario(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session,
        mock_langgraph_agent,
        mock_text_to_speech_service,
    ):
        """Chat, stream, and messages return 403 if current scenario belongs to another user."""
        from app.services.database import database_service
        from tests.integration.test_api.helpers import create_scenario, create_user_with_headers

        other, _ = create_user_with_headers(db_session, "other-chat")
        private_s = create_scenario(db_session, "Other User Private", owner_id=other.id)

        database_service.scenarios.set_scenario(private_s.id)
        try:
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
        finally:
            database_service.scenarios.current_scenario = None
