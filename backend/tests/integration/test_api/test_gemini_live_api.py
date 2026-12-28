"""Integration tests for Gemini Live API endpoints."""

from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.schemas.graph import SummaryFeedbackResponse


@pytest.mark.integration
@pytest.mark.asyncio
class TestSummaryFeedbackEndpoint:
    """Test POST /api/v1/gemini-live/summary-feedback endpoint."""

    @pytest.fixture
    def mock_summary_response(self):
        return SummaryFeedbackResponse(
            lesson_summary="The lesson covered fractions.",
            key_moments="Good questioning technique",
            overall_feedback="Well done overall",
            your_strengths="Clear explanations",
            areas_for_growth="More examples needed",
            next_steps="Try open-ended questions",
            celebration="Great engagement!",
        )

    async def test_summary_feedback_success(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_scenario,
        mock_summary_response,
    ):
        """Test successful summary feedback generation."""
        with patch(
            "app.api.v1.gemini_live.generate_summary_feedback",
            new_callable=AsyncMock,
            return_value=mock_summary_response,
        ):
            response = await async_client.post(
                "/api/v1/gemini-live/summary-feedback",
                headers=authenticated_headers,
                json={
                    "scenario_id": test_scenario.id,
                    "transcript": [
                        {"role": "user", "text": "Hello class!"},
                        {"role": "agent", "text": "Hi teacher!"},
                    ],
                },
            )

            assert response.status_code == 200
            data = response.json()
            assert "summary_feedback" in data
            feedback = data["summary_feedback"]
            assert feedback["lesson_summary"] == "The lesson covered fractions."
            assert feedback["key_moments"] == "Good questioning technique"

    async def test_summary_feedback_fallback_string(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_scenario,
    ):
        """Test summary feedback when service returns fallback string."""
        with patch(
            "app.api.v1.gemini_live.generate_summary_feedback",
            new_callable=AsyncMock,
            return_value="No summary feedback configured for this scenario.",
        ):
            response = await async_client.post(
                "/api/v1/gemini-live/summary-feedback",
                headers=authenticated_headers,
                json={
                    "scenario_id": test_scenario.id,
                    "transcript": [
                        {"role": "user", "text": "Hello!"},
                    ],
                },
            )

            assert response.status_code == 200
            data = response.json()
            assert data["summary_feedback"] == "No summary feedback configured for this scenario."

    async def test_summary_feedback_unauthorized(
        self,
        async_client: AsyncClient,
    ):
        """Test summary feedback without authentication."""
        response = await async_client.post(
            "/api/v1/gemini-live/summary-feedback",
            json={
                "scenario_id": 1,
                "transcript": [
                    {"role": "user", "text": "Hello!"},
                ],
            },
        )
        assert response.status_code == 401

    async def test_summary_feedback_empty_transcript(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_scenario,
        mock_summary_response,
    ):
        """Test summary feedback with empty transcript."""
        with patch(
            "app.api.v1.gemini_live.generate_summary_feedback",
            new_callable=AsyncMock,
            return_value=mock_summary_response,
        ):
            response = await async_client.post(
                "/api/v1/gemini-live/summary-feedback",
                headers=authenticated_headers,
                json={
                    "scenario_id": test_scenario.id,
                    "transcript": [],
                },
            )

            assert response.status_code == 200

    async def test_summary_feedback_invalid_request_body(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
    ):
        """Test summary feedback with missing required fields."""
        response = await async_client.post(
            "/api/v1/gemini-live/summary-feedback",
            headers=authenticated_headers,
            json={},
        )
        assert response.status_code == 422

    async def test_summary_feedback_missing_scenario_id(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
    ):
        """Test summary feedback with missing scenario_id."""
        response = await async_client.post(
            "/api/v1/gemini-live/summary-feedback",
            headers=authenticated_headers,
            json={
                "transcript": [{"role": "user", "text": "Hello"}],
            },
        )
        assert response.status_code == 422

    async def test_summary_feedback_enforces_scenario_access(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session,
    ):
        """Summary feedback returns 404 for missing scenario and 403 for another user's scenario."""
        import uuid

        from app.models.scenario import Scenario
        from app.models.user import User

        missing = await async_client.post(
            "/api/v1/gemini-live/summary-feedback",
            headers=authenticated_headers,
            json={"scenario_id": 999999, "transcript": []},
        )
        assert missing.status_code == 404

        other = User(
            email=f"live-owner-{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=User.hash_password("ValidPassword123!"),
            is_approved=True,
        )
        db_session.add(other)
        db_session.commit()
        db_session.refresh(other)

        private_s = Scenario(
            name="Private Live Scenario",
            description="Private",
            overview="Private",
            system_instructions="Private",
            initial_prompt="Hi",
            teaching_objectives="Obj",
            owner_id=other.id,
        )
        db_session.add(private_s)
        db_session.commit()
        db_session.refresh(private_s)

        forbidden = await async_client.post(
            "/api/v1/gemini-live/summary-feedback",
            headers=authenticated_headers,
            json={"scenario_id": private_s.id, "transcript": []},
        )
        assert forbidden.status_code == 403


class _FakeGeminiLiveSession:
    """In-memory fake matching GeminiLiveSession's interface."""

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.connected = False
        self.closed = False
        self.sent_audio: list[bytes] = []
        self.sent_texts: list[str] = []
        self.queued_messages: list[dict] = []

    async def connect(self) -> None:
        self.connected = True

    async def send_audio(self, pcm_bytes: bytes) -> None:
        self.sent_audio.append(pcm_bytes)

    async def send_text(self, content: str) -> None:
        self.sent_texts.append(content)

    async def receive_messages(self):
        for msg in self.queued_messages:
            yield msg

    async def close(self) -> None:
        self.closed = True


@pytest.mark.integration
class TestGeminiLiveWebSocket:
    """Test /api/v1/gemini-live/ws authentication, relay, and teardown."""

    def test_ws_missing_token_closes_4001(self, test_engine):
        """Connecting without a token closes with code 4001."""
        from starlette.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        from app.main import app

        client = TestClient(app)
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_invalid_token_closes_4001(self, test_engine):
        """Connecting with an invalid token closes with code 4001."""
        from starlette.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        from app.main import app

        client = TestClient(app)
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/api/v1/gemini-live/ws?token=invalid.jwt.token") as ws:
                ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_nonexistent_session_closes_4001(self, test_engine):
        """Valid JWT pointing to a missing session closes with code 4001."""
        from starlette.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        from app.main import app
        from app.utils.auth import create_access_token

        token = create_access_token("missing-session-id", token_type="session").access_token
        client = TestClient(app)
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(f"/api/v1/gemini-live/ws?token={token}") as ws:
                ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_setup_validation_errors(self, test_engine, auth_token: str):
        """Setup frames missing fields or referencing unknown entities return error JSON."""
        from starlette.testclient import TestClient

        from app.main import app

        client = TestClient(app)
        with client.websocket_connect(f"/api/v1/gemini-live/ws?token={auth_token}") as ws:
            ws.send_json({"type": "setup"})
            err1 = ws.receive_json()
            assert err1["type"] == "error"

            ws.send_json({"type": "setup", "scenario_id": 999999, "agent_id": "missing"})
            err2 = ws.receive_json()
            assert err2["type"] == "error"

            ws.send_json({"type": "end"})

    def test_ws_happy_path_relay_and_teardown(
        self,
        test_engine,
        auth_token: str,
        test_scenario,
        test_agent,
    ):
        """Full WS lifecycle: setup, audio/text uplink, relayed frames, and clean close."""
        import base64

        from starlette.testclient import TestClient

        from app.main import app

        created_sessions: list[_FakeGeminiLiveSession] = []

        def factory(*args, **kwargs):
            fake = _FakeGeminiLiveSession(*args, **kwargs)
            fake.queued_messages = [
                {"type": "transcript_user", "text": "Hi "},
                {"type": "transcript_agent", "text": "Hello teacher!"},
                {"type": "audio", "data": base64.b64encode(b"\x01\x02").decode()},
                {"type": "interrupted"},
                {"type": "turn_complete"},
            ]
            created_sessions.append(fake)
            return fake

        client = TestClient(app)
        with patch("app.api.v1.gemini_live.GeminiLiveSession", side_effect=factory):
            with client.websocket_connect(f"/api/v1/gemini-live/ws?token={auth_token}") as ws:
                ws.send_json(
                    {
                        "type": "setup",
                        "scenario_id": test_scenario.id,
                        "agent_id": test_agent.id,
                    }
                )
                setup_msg = ws.receive_json()
                assert setup_msg["type"] == "setup_complete"
                assert setup_msg["initial_prompt"] == test_scenario.initial_prompt

                received_types = []
                for _ in range(5):
                    received_types.append(ws.receive_json()["type"])
                assert received_types == [
                    "transcript_user",
                    "transcript_agent",
                    "audio",
                    "interrupted",
                    "turn_complete",
                ]

                ws.send_json({"type": "audio", "data": base64.b64encode(b"\x00\x01").decode()})
                ws.send_json({"type": "text", "content": "Hi student"})
                ws.send_json({"type": "end"})

        assert len(created_sessions) == 1
        fake = created_sessions[0]
        assert fake.connected is True
        assert fake.closed is True
        assert fake.sent_audio == [b"\x00\x01"]
        assert fake.sent_texts == [test_scenario.initial_prompt, "Hi student"]

    def test_ws_invalid_json_handled_gracefully(self, test_engine, auth_token: str):
        """Malformed JSON frame does not crash the server."""
        from starlette.testclient import TestClient

        from app.main import app

        client = TestClient(app)
        with client.websocket_connect(f"/api/v1/gemini-live/ws?token={auth_token}") as ws:
            ws.send_text("{not valid json")

    def test_ws_rejects_untrusted_origin_before_handshake(self, test_engine, auth_token: str):
        """Untrusted Origin header is rejected with code 4003 before accepting."""
        from starlette.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        from app.main import app

        client = TestClient(app)
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(
                f"/api/v1/gemini-live/ws?token={auth_token}",
                headers={"origin": "https://evil.example.com"},
            ) as ws:
                ws.receive_text()
        assert exc_info.value.code == 4003

    def test_ws_accepts_allowed_origin(self, test_engine, auth_token: str):
        """Trusted Origin from ALLOWED_ORIGINS is accepted."""
        from starlette.testclient import TestClient

        from app.core.config import settings
        from app.main import app

        client = TestClient(app)
        with client.websocket_connect(
            f"/api/v1/gemini-live/ws?token={auth_token}",
            headers={"origin": settings.ALLOWED_ORIGINS[0]},
        ) as ws:
            ws.send_json({"type": "end"})

    def test_ws_setup_denies_other_users_private_scenario(
        self,
        test_engine,
        auth_token: str,
        db_session,
        test_agent,
    ):
        """WS setup targeting another user's private scenario returns an access denied error frame."""
        import uuid

        from starlette.testclient import TestClient

        from app.main import app
        from app.models.scenario import Scenario
        from app.models.user import User

        other = User(
            email=f"ws-owner-{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=User.hash_password("ValidPassword123!"),
            is_approved=True,
        )
        db_session.add(other)
        db_session.commit()
        db_session.refresh(other)

        private_s = Scenario(
            name="Private WS Scenario",
            description="Private",
            overview="Private",
            system_instructions="Private",
            initial_prompt="Hi",
            teaching_objectives="Obj",
            owner_id=other.id,
        )
        db_session.add(private_s)
        db_session.commit()
        db_session.refresh(private_s)

        client = TestClient(app)
        with client.websocket_connect(f"/api/v1/gemini-live/ws?token={auth_token}") as ws:
            ws.send_json(
                {
                    "type": "setup",
                    "scenario_id": private_s.id,
                    "agent_id": test_agent.id,
                }
            )
            err = ws.receive_json()
            assert err["type"] == "error"
            assert "Access denied" in err["message"]
            ws.send_json({"type": "end"})
