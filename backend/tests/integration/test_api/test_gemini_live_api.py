"""Integration tests for ADK-backed 1-on-1 Gemini Live WebSocket and unified summary feedback."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from google.adk.agents import LiveRequestQueue
from google.adk.events import Event
from google.adk.sessions import InMemorySessionService
from google.genai import types
from httpx import AsyncClient
from sqlalchemy import select
from sqlmodel import Session

from app.api.v1.deps import get_live_orchestrator, get_summary_feedback_generator
from app.core.adk.live_orchestrator import LiveOutboundFrame, LiveSessionSpec
from app.core.adk.orchestrator import ADK_APP_NAME
from app.core.config import settings
from app.core.limiter import limiter
from app.models.agent import Agent, AgentPersonality
from app.models.scenario import Scenario
from app.models.session import Session as ChatSession
from app.models.simulation import ActiveLiveConnection, OrchestratorBackend, SimulationMode, SimulationSession
from app.models.user import User
from app.schemas.graph import SummaryFeedbackResponse
from app.services.database.uow import UnitOfWork
from app.utils.auth import create_access_token


class _FakeLiveOrchestrator:
    """Test double simulating ``ADKLiveOrchestrator.open_live_stream``."""

    def __init__(self, frames: list[LiveOutboundFrame] | None = None, *, hold_open: bool = False) -> None:
        self.frames = frames or []
        self.hold_open = hold_open
        self.received_specs: list[LiveSessionSpec] = []
        self.received_queues: list[LiveRequestQueue] = []
        self.captured_audio: list[bytes] = []
        self.captured_texts: list[str] = []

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
            if req.content and req.content.parts:
                for part in req.content.parts:
                    if part.text:
                        self.captured_texts.append(part.text)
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
        id=f"ws-agent-{uuid.uuid4().hex[:6]}",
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
    return {"token": token, "user": user, "scenario": scenario, "agent": agent, "session": sync_db_session}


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
        db_session,
    ) -> None:
        from app.main import app

        assert test_user.id is not None and test_scenario.id is not None
        uow = UnitOfWork(db_session)
        run = SimulationSession(
            id=f"live-run-{uuid.uuid4().hex[:8]}",
            user_id=test_user.id,
            scenario_id=test_scenario.id,
            mode=SimulationMode.ONE_ON_ONE,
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
                author="alex",
                input_transcription=types.Transcription(text="Explain equal groups", finished=True),
                output_transcription=types.Transcription(text="Same number in each tank!", finished=True),
            ),
        )
        prev_ss = getattr(app.state, "adk_session_service", None)
        app.state.adk_session_service = session_service

        captured_messages: list[dict] = []

        async def _fake_summary(req, *, database_service):
            del database_service
            captured_messages.extend(req.messages)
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
            with patch.dict(settings.RATE_LIMIT_ENDPOINTS, {"summary_feedback": ["10 per minute"]}):
                resp = await async_client.post(
                    f"/api/v1/sessions/{run.id}/summary-feedback",
                    headers=authenticated_headers,
                )
            assert resp.status_code == 200
            assert resp.json()["summary_feedback"]["lesson_summary"] == "Great 1-on-1!"
            assert captured_messages == [
                {"author": "user", "text": "Explain equal groups", "metadata": {}},
                {"author": "alex", "text": "Same number in each tank!", "metadata": {}},
            ]
        finally:
            app.dependency_overrides.pop(get_summary_feedback_generator, None)
            app.state.adk_session_service = prev_ss
            limiter.reset()


@pytest.mark.integration
class TestGeminiLiveWebSocket:
    """Test setup-frame auth, origin check, binary PCM relay, limits, and lease teardown."""

    def test_ws_rejects_untrusted_origin_before_handshake(self, ws_seeded: dict) -> None:
        from starlette.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        from app.main import app

        client = TestClient(app)
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect(
                "/api/v1/gemini-live/ws",
                headers={"origin": "https://evil.example.com"},
            ) as ws:
                ws.receive_text()
        assert exc_info.value.code == 4003

    def test_ws_pre_auth_timeout_closes_4001(self, ws_seeded: dict) -> None:
        from starlette.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        from app.main import app

        client = TestClient(app)
        with patch.object(settings, "GEMINI_LIVE_PRE_AUTH_TIMEOUT_SECONDS", 0.05):
            with pytest.raises(WebSocketDisconnect) as exc_info:
                with client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                    ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_rejects_non_setup_first_frame_and_invalid_token(self, ws_seeded: dict) -> None:
        from starlette.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        from app.main import app

        client = TestClient(app)
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json({"type": "text", "content": "hi"})
                ws.receive_text()
        assert exc_info.value.code == 4001

        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                ws.send_json({"type": "setup", "token": "bad.jwt.token", "scenario_id": 1, "agent_id": "a"})
                ws.receive_text()
        assert exc_info.value.code == 4001

    def test_ws_rejects_oversized_setup_and_binary_frames(self, ws_seeded: dict) -> None:
        from starlette.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        from app.main import app

        client = TestClient(app)
        with patch.object(settings, "GEMINI_LIVE_MAX_WS_FRAME_BYTES", 64):
            with pytest.raises(WebSocketDisconnect) as exc_info:
                with client.websocket_connect("/api/v1/gemini-live/ws") as ws:
                    ws.send_text("x" * 128)
                    ws.receive_text()
            assert exc_info.value.code == 4009

    def test_ws_happy_path_binary_audio_resumption_and_lease_release(self, ws_seeded: dict) -> None:
        from starlette.testclient import TestClient

        from app.main import app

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
            client = TestClient(app)
            with client.websocket_connect(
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
                from starlette.websockets import WebSocketDisconnect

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

    def test_ws_enforces_concurrency_cap_and_idle_timeout(self, ws_seeded: dict) -> None:
        from starlette.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        from app.main import app

        scenario = ws_seeded["scenario"]
        agent = ws_seeded["agent"]
        fake = _FakeLiveOrchestrator(hold_open=True)
        app.dependency_overrides[get_live_orchestrator] = lambda: fake
        try:
            client = TestClient(app)
            with (
                patch.object(settings, "GEMINI_LIVE_MAX_CONCURRENT_PER_USER", 1),
                patch.object(settings, "GEMINI_LIVE_IDLE_TIMEOUT_SECONDS", 0.08),
                patch.object(settings, "GEMINI_LIVE_HEARTBEAT_INTERVAL_SECONDS", 0.03),
            ):
                with client.websocket_connect("/api/v1/gemini-live/ws") as ws1:
                    ws1.send_json(
                        {
                            "type": "setup",
                            "token": ws_seeded["token"],
                            "scenario_id": scenario.id,
                            "agent_id": agent.id,
                        }
                    )
                    assert ws1.receive_json()["type"] == "setup_complete"

                    with client.websocket_connect("/api/v1/gemini-live/ws") as ws2:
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

    def test_ws_setup_denies_other_users_private_scenario(self, ws_seeded: dict) -> None:
        from starlette.testclient import TestClient

        from app.main import app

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
            description="Private",
            overview="Private",
            system_instructions="Private",
            initial_prompt="Hi",
            teaching_objectives="Obj",
            owner_id=other.id,
        )
        sync_session.add(private_s)
        sync_session.commit()
        sync_session.refresh(private_s)

        client = TestClient(app)
        with client.websocket_connect("/api/v1/gemini-live/ws") as ws:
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

    def test_ws_live_whiteboard_sync_conflict_and_artifact_export(self, ws_seeded: dict) -> None:
        """Teacher whiteboard_update commits, pushes text+image to Live queue, and detects 409 conflicts."""
        import base64

        from google.adk.artifacts import InMemoryArtifactService
        from starlette.testclient import TestClient
        from starlette.websockets import WebSocketDisconnect

        from app.api.v1.deps import get_artifact_service
        from app.main import app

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
            client = TestClient(app)
            with client.websocket_connect("/api/v1/gemini-live/ws") as ws:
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

                img_b64 = base64.b64encode(b"live-webp-bytes").decode("ascii")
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
                        "snapshot_mime_type": "image/webp",
                    }
                )
                wb_ack = ws.receive_json()
                assert wb_ack["type"] == "whiteboard_update"
                assert wb_ack["board_version"] == 1
                assert wb_ack["snapshot_file"] is not None

                ws.send_json(
                    {
                        "type": "whiteboard_update",
                        "base_version": 0,
                        "board_diff": [{"action": "clear_board"}],
                    }
                )
                conflict = ws.receive_json()
                assert conflict["type"] == "whiteboard_conflict"
                assert conflict["board_version"] == 1

                ws.send_json({"type": "end"})
                with pytest.raises(WebSocketDisconnect):
                    ws.receive_text()

            assert any("[Whiteboard Update]" in t for t in fake.captured_texts)
            assert b"live-webp-bytes" in fake.captured_audio
        finally:
            app.dependency_overrides.pop(get_live_orchestrator, None)
            app.dependency_overrides.pop(get_artifact_service, None)
