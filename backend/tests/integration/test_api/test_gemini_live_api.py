"""Integration tests for Gemini Live API endpoints."""

import base64
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import app
from app.schemas.graph import SummaryFeedbackResponse
from app.utils.auth import create_access_token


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
        from tests.integration.test_api.helpers import create_scenario, create_user_with_headers

        missing = await async_client.post(
            "/api/v1/gemini-live/summary-feedback",
            headers=authenticated_headers,
            json={"scenario_id": 999999, "transcript": []},
        )
        assert missing.status_code == 404

        other, _ = create_user_with_headers(db_session, "live-owner")
        private_s = create_scenario(db_session, "Private Live Scenario", owner_id=other.id)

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

    @pytest.fixture
    def ws_client(self, test_engine) -> TestClient:
        """Return a TestClient bound to the isolated test engine."""
        return TestClient(app)

    def test_ws_missing_token_closes_4001(self, ws_client: TestClient):
        """Connecting without a token closes with code 4001."""
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_invalid_token_closes_4001(self, ws_client: TestClient):
        """Connecting with an invalid token closes with code 4001."""
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws?token=invalid.jwt.token") as ws:
                ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_nonexistent_session_closes_4001(self, ws_client: TestClient):
        """Valid JWT pointing to a missing session closes with code 4001."""
        token = create_access_token("missing-session-id", token_type="session").access_token
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with ws_client.websocket_connect(f"/api/v1/gemini-live/ws?token={token}") as ws:
                ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_setup_validation_errors(self, ws_client: TestClient, auth_token: str):
        """Setup frames missing fields or referencing unknown entities return error JSON."""
        with ws_client.websocket_connect(f"/api/v1/gemini-live/ws?token={auth_token}") as ws:
            ws.send_json({"type": "setup"})
            err1 = ws.receive_json()
            assert err1["type"] == "error"

            ws.send_json({"type": "setup", "scenario_id": 999999, "agent_id": "missing"})
            err2 = ws.receive_json()
            assert err2["type"] == "error"

            ws.send_json({"type": "end"})

    def test_ws_happy_path_relay_and_teardown(
        self,
        ws_client: TestClient,
        auth_token: str,
        test_scenario,
        test_agent,
    ):
        """Full WS lifecycle: setup, audio/text uplink, relayed frames, and clean close."""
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

        with patch("app.api.v1.gemini_live.GeminiLiveSession", side_effect=factory):
            with ws_client.websocket_connect(f"/api/v1/gemini-live/ws?token={auth_token}") as ws:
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

                received_types = [ws.receive_json()["type"] for _ in range(5)]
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

    def test_ws_invalid_json_handled_gracefully(self, ws_client: TestClient, auth_token: str, test_chat_session):
        """Malformed JSON frame logs a warning without triggering an error log."""
        with patch("app.api.v1.gemini_live.logger") as mock_logger:
            with ws_client.websocket_connect(f"/api/v1/gemini-live/ws?token={auth_token}") as ws:
                ws.send_text("{not valid json")

        mock_logger.warning.assert_any_call("gemini_live_ws_invalid_json", session_id=test_chat_session.id)
        mock_logger.error.assert_not_called()

    def test_ws_rejects_untrusted_origin_before_handshake(self, ws_client: TestClient, auth_token: str):
        """Untrusted Origin header is rejected with code 4003 before accepting."""
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with ws_client.websocket_connect(
                f"/api/v1/gemini-live/ws?token={auth_token}",
                headers={"origin": "https://evil.example.com"},
            ) as ws:
                ws.receive_text()
        assert exc_info.value.code == 4003

    def test_ws_accepts_allowed_origin(self, ws_client: TestClient, auth_token: str):
        """Trusted Origin from ALLOWED_ORIGINS is accepted."""
        from app.core.config import settings

        with ws_client.websocket_connect(
            f"/api/v1/gemini-live/ws?token={auth_token}",
            headers={"origin": settings.ALLOWED_ORIGINS[0]},
        ) as ws:
            ws.send_json({"type": "end"})

    def test_ws_setup_denies_other_users_private_scenario(
        self,
        ws_client: TestClient,
        auth_token: str,
        db_session,
        test_agent,
    ):
        """WS setup targeting another user's private scenario returns an access denied error frame."""
        from tests.integration.test_api.helpers import create_scenario, create_user_with_headers

        other, _ = create_user_with_headers(db_session, "ws-owner")
        private_s = create_scenario(db_session, "Private WS Scenario", owner_id=other.id)

        with ws_client.websocket_connect(f"/api/v1/gemini-live/ws?token={auth_token}") as ws:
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

    def test_ws_rejects_missing_origin_in_production(self, ws_client: TestClient, auth_token: str):
        """Missing Origin header is rejected with code 4003 outside the test environment."""
        from app.core.config import Environment

        with patch("app.api.v1.gemini_live.settings") as mock_settings:
            mock_settings.ENVIRONMENT = Environment.PRODUCTION
            mock_settings.ALLOWED_ORIGINS = ["https://app.example.com"]
            with pytest.raises(WebSocketDisconnect) as exc_info:
                with ws_client.websocket_connect(f"/api/v1/gemini-live/ws?token={auth_token}") as ws:
                    ws.receive_text()
        assert exc_info.value.code == 4003

    def test_ws_setup_denies_other_users_private_agent_and_mismatched_scenario(
        self,
        ws_client: TestClient,
        auth_token: str,
        db_session,
        test_scenario,
        test_agent_personality,
    ):
        """WS setup rejects another user's private agent and agents from another scenario."""
        from app.models.agent import Agent
        from tests.integration.test_api.helpers import create_scenario, create_user_with_headers, unique_id

        other, _ = create_user_with_headers(db_session, "ws-agent-owner")
        private_agent = Agent(
            id=unique_id("priv-agent"),
            name="Private Student",
            scenario_id=test_scenario.id,
            agent_personality_id=test_agent_personality.id,
            owner_id=other.id,
        )
        other_scenario = create_scenario(db_session, "Other Global Scenario", owner_id=None)
        mismatched_agent = Agent(
            id=unique_id("mismatch-agent"),
            name="Other Scenario Student",
            scenario_id=other_scenario.id,
            agent_personality_id=test_agent_personality.id,
            owner_id=None,
        )
        db_session.add(private_agent)
        db_session.add(mismatched_agent)
        db_session.commit()

        with ws_client.websocket_connect(f"/api/v1/gemini-live/ws?token={auth_token}") as ws:
            ws.send_json(
                {
                    "type": "setup",
                    "scenario_id": test_scenario.id,
                    "agent_id": private_agent.id,
                }
            )
            err = ws.receive_json()
            assert err["type"] == "error"
            assert "Access denied" in err["message"]

            ws.send_json(
                {
                    "type": "setup",
                    "scenario_id": test_scenario.id,
                    "agent_id": mismatched_agent.id,
                }
            )
            err2 = ws.receive_json()
            assert err2["type"] == "error"
            assert "Access denied" in err2["message"]
            ws.send_json({"type": "end"})
