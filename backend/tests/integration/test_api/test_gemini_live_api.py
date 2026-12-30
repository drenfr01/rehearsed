"""Integration tests for ADK-backed 1-on-1 Gemini Live WebSocket and unified summary feedback."""

import asyncio
import base64
import uuid
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from google.adk.agents import LiveRequestQueue
from google.adk.artifacts import InMemoryArtifactService
from google.adk.events import Event
from google.adk.sessions import InMemorySessionService
from google.genai import errors as genai_errors
from google.genai import types
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import Session
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.exceptions import ConnectionClosedError
from websockets.frames import Close

from app.api.v1.deps import get_artifact_service, get_live_orchestrator, get_summary_feedback_generator
from app.core.adk.live_orchestrator import LiveOutboundFrame, LiveSessionSpec
from app.core.adk.orchestrator import ADK_APP_NAME
from app.core.config import Environment, settings
from app.core.limiter import limiter
from app.main import app
from app.models.agent import Agent, AgentPersonality
from app.models.agent_llm_config import AgentLlmConfig, AgentType, ThinkingLevel
from app.models.feedback import Feedback, FeedbackType
from app.models.llm_model import LlmModel
from app.models.scenario import Scenario
from app.models.session import Session as ChatSession
from app.models.simulation import ActiveLiveConnection, OrchestratorBackend, SimulationMode, SimulationSession
from app.models.user import User
from app.schemas.feedback import SummaryFeedbackResponse
from app.services.database.uow import UnitOfWork
from app.utils.auth import create_access_token
from tests.integration.test_api.helpers import unique_id


class _FakeLiveOrchestrator:
    """Test double simulating ``ADKLiveOrchestrator.open_live_stream``."""

    def __init__(self, frames: list[LiveOutboundFrame] | None = None, *, hold_open: bool = False) -> None:
        self.frames = frames or []
        self.hold_open = hold_open
        self.received_specs: list[LiveSessionSpec] = []
        self.received_queues: list[LiveRequestQueue] = []
        self.captured_audio: list[bytes] = []
        self.captured_texts: list[str] = []
        self.captured_requests: list[tuple[str, object]] = []

    async def open_live_stream(
        self,
        spec: LiveSessionSpec,
        queue: LiveRequestQueue,
    ) -> AsyncIterator[LiveOutboundFrame]:
        self.received_specs.append(spec)
        self.received_queues.append(queue)
        for frame in self.frames:
            yield frame
        while True:
            req = await queue.get()
            if req.close:
                return
            if req.blob and req.blob.data:
                self.captured_audio.append(req.blob.data)
                self.captured_requests.append(("blob", (req.blob.mime_type, req.blob.data)))
            if req.content and req.content.parts:
                for part in req.content.parts:
                    if part.text:
                        self.captured_texts.append(part.text)
                        self.captured_requests.append(("text", (part.text, getattr(req, "partial", False))))
            if not self.hold_open:
                await asyncio.sleep(0)


@pytest.fixture
def ws_seeded(sync_db_session: Session) -> dict:
    """Seed user, session, scenario, personality, and agent for WS tests."""
    user = User(
        email=f"ws-test-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=User.hash_password("ValidPassword123!"),
        is_approved=True,
    )
    sync_db_session.add(user)
    sync_db_session.commit()
    sync_db_session.refresh(user)

    chat_session = ChatSession(id=str(uuid.uuid4()), user_id=user.id, name="Live Session")
    sync_db_session.add(chat_session)

    scenario = Scenario(
        name="WS Test Scenario",
        description="Desc",
        overview="Overview",
        system_instructions="Instructions",
        initial_prompt="Let's begin!",
        teaching_objectives="Obj",
    )
    sync_db_session.add(scenario)

    personality = AgentPersonality(name=f"ws-p-{uuid.uuid4().hex[:6]}", personality_description="Curious")
    sync_db_session.add(personality)
    sync_db_session.commit()
    sync_db_session.refresh(scenario)
    sync_db_session.refresh(personality)

    agent = Agent(
        id=unique_id("ws-agent"),
        name="Alex",
        scenario_id=scenario.id,
        agent_personality_id=personality.id,
        display_text_color="blue",
        avatar_gcs_uri="",
        objective="Learn",
        instructions="Speak naturally",
        constraints="Stay in persona",
        context="Grade 5",
    )
    sync_db_session.add(agent)
    sync_db_session.commit()
    sync_db_session.refresh(agent)

    token = create_access_token(str(chat_session.id), token_type="session").access_token
    return {
        "token": token,
        "user": user,
        "scenario": scenario,
        "personality": personality,
        "agent": agent,
        "session": sync_db_session,
    }


@pytest.mark.integration
class TestRetiredLiveSummaryFeedback:
    """Verify legacy browser-transcript endpoint is gone and unified route handles Live runs."""

    async def test_legacy_gemini_live_summary_endpoint_removed(self, async_client: AsyncClient) -> None:
        resp = await async_client.post(
            "/api/v1/gemini-live/summary-feedback", json={"scenario_id": 1, "transcript": []}
        )
        assert resp.status_code == 404

    async def test_unified_summary_feedback_reads_live_transcriptions_and_rate_limits(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        test_user: User,
        test_scenario: Scenario,
        db_session: AsyncSession,
    ) -> None:
        assert test_user.id is not None and test_scenario.id is not None
        uow = UnitOfWork(db_session)
        run = SimulationSession(
            id=f"live-run-{uuid.uuid4().hex[:8]}",
            user_id=test_user.id,
            scenario_id=test_scenario.id,
            mode=SimulationMode.ONE_ON_ONE,
            scenario_snapshot={"agents": [{"id": "agent-alex", "name": "Alex Chen"}]},
            orchestrator_backend=OrchestratorBackend.ADK,
            research_subject_id="subj_live",
            app_version="test",
            prompt_template_version="v1",
        )
        await uow.simulation_sessions.create_run(run)
        await uow.flush()

        session_service = InMemorySessionService()
        adk_sess = await session_service.create_session(
            app_name=ADK_APP_NAME,
            user_id=str(test_user.id),
            session_id=run.id,
        )
        await session_service.append_event(
            adk_sess,
            Event(
                author="alex_chen",
                input_transcription=types.Transcription(text="Explain equal groups", finished=True),
                output_transcription=types.Transcription(text="Same number in each tank!", finished=True),
            ),
        )
        prev_ss = getattr(app.state, "adk_session_service", None)
        app.state.adk_session_service = session_service

        captured_messages: list[dict] = []
        captured_student_names: dict[str, str] = {}

        async def _fake_summary(req, *, database_service, client=None):
            del database_service, client
            captured_messages.extend(req.messages)
            captured_student_names.update(req.student_names or {})
            return SummaryFeedbackResponse(
                lesson_summary="Great 1-on-1!",
                key_moments="Explained equal groups.",
                overall_feedback="Clear prompts.",
                your_strengths="Pacing",
                areas_for_growth="Peer press",
                next_steps="Try remainders.",
                celebration="Nice job!",
            )

        app.dependency_overrides[get_summary_feedback_generator] = lambda: _fake_summary
        limiter.reset()
        try:
            with patch.dict(settings.RATE_LIMIT_ENDPOINTS, {"create_session_summary_feedback": ["10 per minute"]}):
                resp = await async_client.post(
                    f"/api/v1/sessions/{run.id}/summary-feedback",
                    headers=authenticated_headers,
                )
            assert resp.status_code == 200
            assert resp.json()["summary_feedback"]["lesson_summary"] == "Great 1-on-1!"
            assert captured_messages == [
                {"author": "user", "text": "Explain equal groups", "metadata": {}},
                {"author": "alex_chen", "text": "Same number in each tank!", "metadata": {}},
            ]
            assert captured_student_names["alex_chen"] == "Alex Chen"
        finally:
            app.dependency_overrides.pop(get_summary_feedback_generator, None)
            app.state.adk_session_service = prev_ss
            limiter.reset()


@pytest.mark.integration
class TestGeminiLiveWebSocket:
    """Test setup-frame auth, origin check, binary PCM relay, limits, and lease teardown."""

    @pytest.fixture
    def ws_client(self, sync_db_session: Session) -> TestClient:
        """Return a TestClient bound to the isolated sync test engine."""
        return TestClient(app)

    def test_ws_rejects_untrusted_origin_before_handshake(self, ws_client: TestClient, ws_seeded: dict) -> None:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with ws_client.websocket_connect(
                "/api/v1/gemini-live/ws",
                headers={"origin": "https://evil.example.com"},
            ) as ws:
                ws.receive_text()
        assert exc_info.value.code == 4003

    def test_ws_rejects_missing_origin_in_production(self, ws_client: TestClient, ws_seeded: dict) -> None:
        with patch("app.api.v1.gemini_live.settings") as mock_settings:
            mock_settings.ENVIRONMENT = Environment.PRODUCTION
            mock_settings.ALLOWED_ORIGINS = ["https://app.example.com"]
            with pytest.raises(WebSocketDisconnect) as exc_info:
                with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                    ws.receive_text()
        assert exc_info.value.code == 4003

    def test_ws_pre_auth_timeout_closes_4001(self, ws_client: TestClient, ws_seeded: dict) -> None:
        with patch.object(settings, "GEMINI_LIVE_PRE_AUTH_TIMEOUT_SECONDS", 0.05):
            with pytest.raises(WebSocketDisconnect) as exc_info:
                with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                    ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_rejects_non_setup_first_frame_and_invalid_token(self, ws_client: TestClient, ws_seeded: dict) -> None:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json({"type": "text", "content": "hi"})
                ws.receive_text()
        assert exc_info.value.code == 4001

        with pytest.raises(WebSocketDisconnect) as exc_info:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json({"type": "setup", "token": "bad.jwt.token", "scenario_id": 1, "agent_id": "a"})
                ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_rejects_unapproved_user(self, ws_client: TestClient, ws_seeded: dict) -> None:
        """Unapproved accounts cannot open Gemini Live voice sessions even with a valid JWT."""
        sync_session: Session = ws_seeded["session"]
        pending_user = User(
            email=f"ws-pending-{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=User.hash_password("ValidPassword123!"),
            is_approved=False,
        )
        sync_session.add(pending_user)
        sync_session.commit()
        sync_session.refresh(pending_user)

        pending_token = create_access_token(str(pending_user.id), token_type="user").access_token
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json(
                    {
                        "type": "setup",
                        "token": pending_token,
                        "scenario_id": ws_seeded["scenario"].id,
                        "agent_id": ws_seeded["agent"].id,
                    }
                )
                ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_rejects_oversized_setup_and_binary_frames(self, ws_client: TestClient, ws_seeded: dict) -> None:
        with patch.object(settings, "GEMINI_LIVE_MAX_WS_FRAME_BYTES", 64):
            with pytest.raises(WebSocketDisconnect) as exc_info:
                with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                    ws.send_text("x" * 128)
                    ws.receive_text()
            assert exc_info.value.code == 4009

    def test_ws_happy_path_binary_audio_resumption_and_lease_release(
        self, ws_client: TestClient, ws_seeded: dict
    ) -> None:
        scenario = ws_seeded["scenario"]
        agent = ws_seeded["agent"]
        fake = _FakeLiveOrchestrator(
            frames=[
                LiveOutboundFrame(json_payload={"type": "transcript_user", "text": "Hi"}),
                LiveOutboundFrame(json_payload={"type": "transcript_agent", "text": "Hello!"}),
                LiveOutboundFrame(audio_bytes=b"\x01\x02\x03\x04"),
                LiveOutboundFrame(json_payload={"type": "interrupted"}),
                LiveOutboundFrame(
                    json_payload={"type": "resumption_update", "resumable": True},
                    resumption_handle="resume-123",
                ),
                LiveOutboundFrame(json_payload={"type": "turn_complete"}),
            ]
        )
        app.dependency_overrides[get_live_orchestrator] = lambda: fake
        try:
            with ws_client.websocket_connect(
                "/api/v1/gemini-live/ws",
                headers={"origin": settings.ALLOWED_ORIGINS[0]},
            ) as ws:
                ws.send_json(
                    {
                        "type": "setup",
                        "token": ws_seeded["token"],
                        "scenario_id": scenario.id,
                        "agent_id": agent.id,
                    }
                )
                setup_msg = ws.receive_json()
                assert setup_msg["type"] == "setup_complete"
                assert setup_msg["run_id"]
                assert setup_msg["initial_prompt"] == scenario.initial_prompt

                assert ws.receive_json() == {"type": "transcript_user", "text": "Hi"}
                assert ws.receive_json() == {"type": "transcript_agent", "text": "Hello!"}
                assert ws.receive_bytes() == b"\x01\x02\x03\x04"
                assert ws.receive_json() == {"type": "interrupted"}
                assert ws.receive_json() == {"type": "resumption_update", "resumable": True}
                assert ws.receive_json() == {"type": "turn_complete"}

                ws.send_bytes(b"\x10\x20\x30\x40")
                ws.send_json({"type": "text", "content": "Follow up"})
                ws.send_json({"type": "end"})
                with pytest.raises(WebSocketDisconnect) as close_exc:
                    ws.receive_text()
                assert close_exc.value.code == 1000
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)

        assert b"\x10\x20\x30\x40" in fake.captured_audio
        assert scenario.initial_prompt in fake.captured_texts
        assert "Follow up" in fake.captured_texts

        sync_session: Session = ws_seeded["session"]
        conns = sync_session.execute(select(ActiveLiveConnection)).scalars().all()
        assert len(conns) == 1
        assert conns[0].disconnected_at is not None
        assert conns[0].resumption_handle == "resume-123"

    def test_ws_enforces_concurrency_cap_and_idle_timeout(self, ws_client: TestClient, ws_seeded: dict) -> None:
        scenario = ws_seeded["scenario"]
        agent = ws_seeded["agent"]
        fake = _FakeLiveOrchestrator(hold_open=True)
        app.dependency_overrides[get_live_orchestrator] = lambda: fake
        try:
            with (
                patch.object(settings, "GEMINI_LIVE_MAX_CONCURRENT_PER_USER", 1),
                patch.object(settings, "GEMINI_LIVE_IDLE_TIMEOUT_SECONDS", 0.08),
                patch.object(settings, "GEMINI_LIVE_HEARTBEAT_INTERVAL_SECONDS", 0.03),
            ):
                with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws1:
                    ws1.send_json(
                        {
                            "type": "setup",
                            "token": ws_seeded["token"],
                            "scenario_id": scenario.id,
                            "agent_id": agent.id,
                        }
                    )
                    assert ws1.receive_json()["type"] == "setup_complete"

                    with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws2:
                        ws2.send_json(
                            {
                                "type": "setup",
                                "token": ws_seeded["token"],
                                "scenario_id": scenario.id,
                                "agent_id": agent.id,
                            }
                        )
                        err = ws2.receive_json()
                        assert err["code"] == "concurrency_exceeded"
                        with pytest.raises(WebSocketDisconnect) as exc2:
                            ws2.receive_text()
                        assert exc2.value.code == 4029

                    ended = ws1.receive_json()
                    assert ended == {"type": "session_ended", "reason": "idle_timeout"}
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)

    def test_ws_setup_denies_other_users_private_scenario(self, ws_client: TestClient, ws_seeded: dict) -> None:
        sync_session: Session = ws_seeded["session"]
        other = User(
            email=f"ws-owner-{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=User.hash_password("ValidPassword123!"),
            is_approved=True,
        )
        sync_session.add(other)
        sync_session.commit()
        sync_session.refresh(other)

        private_s = Scenario(
            name="Private WS Scenario",
            description="Private description",
            overview="Private overview",
            system_instructions="Private instructions",
            initial_prompt="Hi",
            teaching_objectives="Obj",
            owner_id=other.id,
        )
        sync_session.add(private_s)
        sync_session.commit()
        sync_session.refresh(private_s)

        with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
            ws.send_json(
                {
                    "type": "setup",
                    "token": ws_seeded["token"],
                    "scenario_id": private_s.id,
                    "agent_id": ws_seeded["agent"].id,
                }
            )
            err = ws.receive_json()
            assert err["type"] == "error"
            assert "Access denied" in err["message"]

    def test_ws_live_whiteboard_sync_conflict_and_artifact_export(
        self,
        ws_client: TestClient,
        ws_seeded: dict,
    ) -> None:
        """Teacher whiteboard_update commits, pushes text+image to Live queue, and detects 409 conflicts."""
        sync_session: Session = ws_seeded["session"]
        scenario: Scenario = ws_seeded["scenario"]
        scenario.whiteboard_enabled = True
        scenario.representation_rules = "Label every group."
        sync_session.add(scenario)
        sync_session.commit()

        fake = _FakeLiveOrchestrator(hold_open=True)
        artifacts = InMemoryArtifactService()
        app.dependency_overrides[get_live_orchestrator] = lambda: fake
        app.dependency_overrides[get_artifact_service] = lambda: artifacts
        try:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json(
                    {
                        "type": "setup",
                        "token": ws_seeded["token"],
                        "scenario_id": scenario.id,
                        "agent_id": ws_seeded["agent"].id,
                    }
                )
                setup_msg = ws.receive_json()
                assert setup_msg["type"] == "setup_complete"
                assert setup_msg["whiteboard_enabled"] is True

                img_b64 = base64.b64encode(b"live-jpeg-bytes").decode("ascii")
                ws.send_json(
                    {
                        "type": "whiteboard_update",
                        "base_version": 0,
                        "board_diff": [
                            {"action": "add_group", "element_id": "el_live_1", "item_count": 3, "label": "Tank 1"}
                        ],
                        "freehand_strokes": [{"id": "s1", "color": "#111", "width": 3, "points": [0, 0, 10, 10]}],
                        "freehand_changed": True,
                        "focused_element_id": "el_live_1",
                        "snapshot_base64": img_b64,
                        "snapshot_mime_type": "image/jpeg",
                    }
                )
                wb_ack = ws.receive_json()
                assert wb_ack["type"] == "whiteboard_update"
                assert wb_ack["board_version"] == 1
                assert wb_ack["snapshot_file"] is not None

                # Structured-only edit (freehand_changed=False) with snapshot also streams image before silent text
                struct_img_b64 = base64.b64encode(b"live-struct-jpeg").decode("ascii")
                ws.send_json(
                    {
                        "type": "whiteboard_update",
                        "base_version": 1,
                        "board_diff": [{"action": "add_box", "element_id": "el_live_2", "label": "Tank 2"}],
                        "freehand_changed": False,
                        "snapshot_base64": struct_img_b64,
                        "snapshot_mime_type": "image/jpeg",
                    }
                )
                wb_ack_2 = ws.receive_json()
                assert wb_ack_2["type"] == "whiteboard_update"
                assert wb_ack_2["board_version"] == 2

                ws.send_json(
                    {
                        "type": "whiteboard_update",
                        "base_version": 0,
                        "board_diff": [{"action": "clear_board"}],
                    }
                )
                conflict = ws.receive_json()
                assert conflict["type"] == "whiteboard_conflict"
                assert conflict["board_version"] == 2

                ws.send_json({"type": "text", "content": "What do you see?"})
                ws.send_json({"type": "end"})
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_text()

            wb_reqs = [
                r
                for r in fake.captured_requests
                if r[0] == "blob" or (r[0] == "text" and "[Whiteboard Update]" in r[1][0])
            ]
            # Each snapshot blob must arrive BEFORE its silent (partial=True) [Whiteboard Update] text
            assert wb_reqs[0] == ("blob", ("image/jpeg", b"live-jpeg-bytes"))
            assert wb_reqs[1][0] == "text" and wb_reqs[1][1][1] is True
            assert wb_reqs[2] == ("blob", ("image/jpeg", b"live-struct-jpeg"))
            assert wb_reqs[3][0] == "text" and wb_reqs[3][1][1] is True
            # Explicit chat text still completes the turn (partial=False)
            assert ("text", ("What do you see?", False)) in fake.captured_requests
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)
            app.dependency_overrides.pop(get_artifact_service, None)

    def test_ws_setup_denies_other_users_private_agent_and_mismatched_scenario(
        self,
        ws_client: TestClient,
        ws_seeded: dict,
    ) -> None:
        """WS setup rejects another user's private agent and agents from another scenario."""
        sync_session: Session = ws_seeded["session"]
        scenario: Scenario = ws_seeded["scenario"]
        personality: AgentPersonality = ws_seeded["personality"]

        other = User(
            email=f"ws-agent-owner-{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=User.hash_password("ValidPassword123!"),
            is_approved=True,
        )
        other_scenario = Scenario(
            name="Other Global Scenario",
            description="Other description",
            overview="Other overview",
            system_instructions="Other instructions",
            initial_prompt="Hi",
            teaching_objectives="Obj",
            owner_id=None,
        )
        sync_session.add_all([other, other_scenario])
        sync_session.commit()
        sync_session.refresh(other)
        sync_session.refresh(other_scenario)

        private_agent = Agent(
            id=unique_id("priv-agent"),
            name="Private Student",
            scenario_id=scenario.id,
            agent_personality_id=personality.id,
            owner_id=other.id,
        )
        mismatched_agent = Agent(
            id=unique_id("mismatch-agent"),
            name="Other Scenario Student",
            scenario_id=other_scenario.id,
            agent_personality_id=personality.id,
            owner_id=None,
        )
        sync_session.add_all([private_agent, mismatched_agent])
        sync_session.commit()

        with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
            ws.send_json(
                {
                    "type": "setup",
                    "token": ws_seeded["token"],
                    "scenario_id": scenario.id,
                    "agent_id": private_agent.id,
                }
            )
            err = ws.receive_json()
            assert err["type"] == "error"
            assert "Access denied" in err["message"]

        with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
            ws.send_json(
                {
                    "type": "setup",
                    "token": ws_seeded["token"],
                    "scenario_id": scenario.id,
                    "agent_id": mismatched_agent.id,
                }
            )
            err2 = ws.receive_json()
            assert err2["type"] == "error"
            assert "Access denied" in err2["message"]

    def test_ws_silent_pcm_frames_do_not_defeat_idle_timeout(
        self,
        ws_client: TestClient,
        ws_seeded: dict,
    ) -> None:
        """Continuous silent PCM audio frames must not reset the idle-silence guardrail."""
        fake = _FakeLiveOrchestrator(hold_open=True)
        app.dependency_overrides[get_live_orchestrator] = lambda: fake
        try:
            with (
                patch.object(settings, "GEMINI_LIVE_IDLE_TIMEOUT_SECONDS", 0.08),
                patch.object(settings, "GEMINI_LIVE_HEARTBEAT_INTERVAL_SECONDS", 0.02),
            ):
                with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                    ws.send_json(
                        {
                            "type": "setup",
                            "token": ws_seeded["token"],
                            "scenario_id": ws_seeded["scenario"].id,
                            "agent_id": ws_seeded["agent"].id,
                        }
                    )
                    assert ws.receive_json()["type"] == "setup_complete"
                    # Send continuous silent PCM frames while waiting for idle timeout
                    ws.send_bytes(b"\x00\x00" * 160)
                    ws.send_bytes(b"\x00\x00" * 160)
                    ended = ws.receive_json()
                    assert ended == {"type": "session_ended", "reason": "idle_timeout"}
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)

    @pytest.mark.parametrize(
        "exc_factory",
        [
            lambda: genai_errors.APIError(503, {"error": {"message": "upstream unavailable"}}),
            lambda: ConnectionClosedError(Close(1011, "server crash"), None),
        ],
    )
    def test_ws_closes_cleanly_and_releases_lease_on_live_stream_error(
        self,
        ws_client: TestClient,
        ws_seeded: dict,
        exc_factory,
    ) -> None:
        """APIError / ConnectionClosed from ADK Live must notify client, close WS, and release lease."""

        class _FailingOrchestrator:
            async def open_live_stream(self, spec: LiveSessionSpec, queue: LiveRequestQueue):
                del spec, queue
                raise exc_factory()
                yield  # pragma: no cover

        app.dependency_overrides[get_live_orchestrator] = lambda: _FailingOrchestrator()
        try:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json(
                    {
                        "type": "setup",
                        "token": ws_seeded["token"],
                        "scenario_id": ws_seeded["scenario"].id,
                        "agent_id": ws_seeded["agent"].id,
                    }
                )
                assert ws.receive_json()["type"] == "setup_complete"
                err = ws.receive_json()
                assert err["type"] == "error"
                assert err["code"] == "live_stream_error"
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_text()
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)

        conns = ws_seeded["session"].execute(select(ActiveLiveConnection)).scalars().all()
        assert len(conns) == 1
        assert conns[0].disconnected_at is not None

    def test_ws_closes_cleanly_when_live_stream_ends_normally(
        self,
        ws_client: TestClient,
        ws_seeded: dict,
    ) -> None:
        """When ADK Live stream completes cleanly, the bridge must close WS instead of hanging."""

        class _FiniteOrchestrator:
            async def open_live_stream(self, spec: LiveSessionSpec, queue: LiveRequestQueue):
                del spec, queue
                yield LiveOutboundFrame(
                    json_payload={"type": "transcript_agent", "text": "Bye!", "is_final": True},
                    is_conversation_activity=True,
                )

        app.dependency_overrides[get_live_orchestrator] = lambda: _FiniteOrchestrator()
        try:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json(
                    {
                        "type": "setup",
                        "token": ws_seeded["token"],
                        "scenario_id": ws_seeded["scenario"].id,
                        "agent_id": ws_seeded["agent"].id,
                    }
                )
                assert ws.receive_json()["type"] == "setup_complete"
                assert ws.receive_json() == {
                    "type": "transcript_agent",
                    "text": "Bye!",
                    "is_final": True,
                }
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    ws.receive_text()
                assert exc_info.value.code == 1000
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)

    def test_ws_resumed_session_skips_initial_prompt_and_rejects_classroom_run(
        self,
        ws_client: TestClient,
        ws_seeded: dict,
    ) -> None:
        """Resuming a 1-on-1 run skips initial_prompt; attaching a classroom run_id is denied."""
        sync_session: Session = ws_seeded["session"]
        scenario: Scenario = ws_seeded["scenario"]
        agent: Agent = ws_seeded["agent"]
        user: User = ws_seeded["user"]
        assert user.id is not None and scenario.id is not None

        classroom_run = SimulationSession(
            id=f"cls-run-{uuid.uuid4().hex[:8]}",
            user_id=user.id,
            scenario_id=scenario.id,
            mode=SimulationMode.CLASSROOM,
            orchestrator_backend=OrchestratorBackend.ADK,
            research_subject_id="subj_cls",
            app_version="test",
            prompt_template_version="v1",
        )
        live_run = SimulationSession(
            id=f"live-resume-{uuid.uuid4().hex[:8]}",
            user_id=user.id,
            scenario_id=scenario.id,
            mode=SimulationMode.ONE_ON_ONE,
            orchestrator_backend=OrchestratorBackend.ADK,
            research_subject_id="subj_live",
            app_version="test",
            prompt_template_version="v1",
        )
        prev_conn = ActiveLiveConnection(
            id=str(uuid.uuid4()),
            user_id=user.id,
            run_id=live_run.id,
            resumption_handle="saved-handle-99",
            expires_at=live_run.created_at,
            disconnected_at=live_run.created_at,
        )
        sync_session.add_all([classroom_run, live_run])
        sync_session.flush()
        sync_session.add(prev_conn)
        sync_session.commit()

        # Classroom run_id must be rejected
        with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
            ws.send_json(
                {
                    "type": "setup",
                    "token": ws_seeded["token"],
                    "scenario_id": scenario.id,
                    "agent_id": agent.id,
                    "run_id": classroom_run.id,
                }
            )
            err = ws.receive_json()
            assert err["type"] == "error"

        # Resumed 1-on-1 run must NOT re-send initial_prompt
        fake = _FakeLiveOrchestrator(hold_open=True)
        app.dependency_overrides[get_live_orchestrator] = lambda: fake
        try:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json(
                    {
                        "type": "setup",
                        "token": ws_seeded["token"],
                        "scenario_id": scenario.id,
                        "agent_id": agent.id,
                        "run_id": live_run.id,
                    }
                )
                setup_msg = ws.receive_json()
                assert setup_msg["type"] == "setup_complete"
                assert setup_msg["run_id"] == live_run.id
                assert "initial_prompt" not in setup_msg
                ws.send_json({"type": "end"})
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)

        assert fake.received_specs[0].resumption_handle == "saved-handle-99"
        assert scenario.initial_prompt not in fake.captured_texts

    def test_ws_auto_created_run_freezes_full_snapshot_with_summary_feedback(
        self,
        ws_client: TestClient,
        ws_seeded: dict,
    ) -> None:
        """Auto-created 1-on-1 SimulationSession freezes full scenario snapshot including feedback."""
        sync_session: Session = ws_seeded["session"]
        scenario: Scenario = ws_seeded["scenario"]
        assert scenario.id is not None

        summary_fb = Feedback(
            scenario_id=scenario.id,
            feedback_type=FeedbackType.SUMMARY,
            objective="Evaluate questioning",
            instructions="Highlight strengths",
            constraints="Be concise",
            context="Math 1-on-1",
            output_format="JSON",
        )
        sync_session.add(summary_fb)
        sync_session.commit()

        fake = _FakeLiveOrchestrator(hold_open=True)
        app.dependency_overrides[get_live_orchestrator] = lambda: fake
        try:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json(
                    {
                        "type": "setup",
                        "token": ws_seeded["token"],
                        "scenario_id": scenario.id,
                        "agent_id": ws_seeded["agent"].id,
                    }
                )
                setup_msg = ws.receive_json()
                run_id = setup_msg["run_id"]
                ws.send_json({"type": "end"})
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)

        run = sync_session.get(SimulationSession, run_id)
        assert run is not None
        assert run.scenario_snapshot["feedback"]["summary"]["objective"] == "Evaluate questioning"
        assert run.scenario_snapshot["agents"][0]["objective"] == "Learn"

    def test_ws_heartbeat_survives_transient_db_error(
        self,
        ws_client: TestClient,
        ws_seeded: dict,
    ) -> None:
        """A transient SQLAlchemyError during renew_lease must not kill the live session."""
        fake = _FakeLiveOrchestrator(hold_open=True)
        app.dependency_overrides[get_live_orchestrator] = lambda: fake
        calls = 0

        async def _flaky_renew(self, connection_id: str, *, ttl_seconds: int, resumption_handle: str | None = None):
            nonlocal calls
            del self, connection_id, ttl_seconds, resumption_handle
            calls += 1
            if calls == 1:
                raise SQLAlchemyError("transient db blip")
            return True

        try:
            with (
                patch.object(settings, "GEMINI_LIVE_HEARTBEAT_INTERVAL_SECONDS", 0.02),
                patch.object(settings, "GEMINI_LIVE_IDLE_TIMEOUT_SECONDS", 0.12),
                patch("app.services.database.live_connection.LiveConnectionRepository.renew_lease", _flaky_renew),
            ):
                with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                    ws.send_json(
                        {
                            "type": "setup",
                            "token": ws_seeded["token"],
                            "scenario_id": ws_seeded["scenario"].id,
                            "agent_id": ws_seeded["agent"].id,
                        }
                    )
                    assert ws.receive_json()["type"] == "setup_complete"
                    ended = ws.receive_json()
                    assert ended == {"type": "session_ended", "reason": "idle_timeout"}
            assert calls >= 2
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)

    def test_ws_uses_db_configured_gemini_live_model_and_thinking_level(
        self,
        ws_client: TestClient,
        ws_seeded: dict,
    ) -> None:
        """Admin-configured gemini_live model and thinking_level flow into LiveSessionSpec."""
        sync_session: Session = ws_seeded["session"]
        live_model = LlmModel(name="gemini-live-1")
        sync_session.add(live_model)
        sync_session.commit()
        sync_session.refresh(live_model)
        assert live_model.id is not None

        sync_session.add(
            AgentLlmConfig(
                agent_type=AgentType.GEMINI_LIVE,
                llm_model_id=live_model.id,
                thinking_level=ThinkingLevel.HIGH,
            )
        )
        sync_session.commit()

        fake = _FakeLiveOrchestrator(hold_open=True)
        app.dependency_overrides[get_live_orchestrator] = lambda: fake
        try:
            with ws_client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json(
                    {
                        "type": "setup",
                        "token": ws_seeded["token"],
                        "scenario_id": ws_seeded["scenario"].id,
                        "agent_id": ws_seeded["agent"].id,
                    }
                )
                assert ws.receive_json()["type"] == "setup_complete"
                ws.send_json({"type": "end"})
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)

        assert fake.received_specs[0].model_name == "gemini-live-1"
        assert fake.received_specs[0].thinking_level == ThinkingLevel.HIGH
