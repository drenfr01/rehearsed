"""Integration tests for cascade delete across Postgres/ADK/artifacts and per-session caps."""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from fastapi.testclient import TestClient
from google.adk.agents import LiveRequestQueue
from google.adk.artifacts import InMemoryArtifactService
from google.adk.events import Event
from google.adk.sessions import InMemorySessionService
from google.genai import types
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import Session, col, select

from app.api.v1.deps import get_artifact_service, get_classroom_orchestrator, get_live_orchestrator
from app.core.adk.live_orchestrator import LiveOutboundFrame, LiveSessionSpec, translate_live_event
from app.core.adk.orchestrator import ADK_APP_NAME, ADKClassroomOrchestrator, ADKOrchestratorDeps
from app.core.config import settings
from app.core.whiteboard.artifacts import save_whiteboard_snapshot
from app.main import app
from app.models.agent import Agent, AgentPersonality
from app.models.scenario import Scenario
from app.models.session import Session as ChatSession
from app.models.simulation import (
    InlineFeedbackRecord,
    InlineFeedbackStatus,
    OrchestratorBackend,
    SimulationMode,
    SimulationSession,
    TurnIdempotency,
    TurnStatus,
    WhiteboardActor,
    WhiteboardHistory,
    WhiteboardState,
)
from app.models.user import User
from app.services.database import database_service
from app.utils.auth import create_access_token


class _CapTestLiveOrchestrator:
    """Fake ADK Live orchestrator emitting a configurable sequence of frames."""

    def __init__(self, frames: list[LiveOutboundFrame]) -> None:
        self._frames = frames

    async def open_live_stream(
        self,
        spec: LiveSessionSpec,
        queue: LiveRequestQueue,
    ) -> AsyncIterator[LiveOutboundFrame]:
        del spec
        for frame in self._frames:
            yield frame
        while True:
            req = await queue.get()
            if req.close:
                return
            await asyncio.sleep(0)


@pytest.mark.unit
def test_translate_live_event_attaches_usage_metadata_tokens() -> None:
    """Verify ``translate_live_event`` captures token counts from ``usage_metadata``."""
    event = Event(
        author="alex",
        turn_complete=True,
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=40,
            candidates_token_count=25,
            total_token_count=65,
        ),
    )
    frames = translate_live_event(event)
    assert len(frames) == 1
    assert frames[0].json_payload == {"type": "turn_complete"}
    assert frames[0].token_count == 65


@pytest.mark.integration
@pytest.mark.asyncio
class TestCascadeDeleteAndSessionCaps:
    """Verify full cascade cleanup and 429/session_ended caps across Classroom and Live."""

    async def test_cascade_delete_purges_postgres_adk_and_artifacts(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
        test_user: User,
        test_scenario: Scenario,
    ) -> None:
        """DELETE /api/v1/sessions/{run_id} clears artifacts, ADK session, and all public child rows."""
        assert test_user.id is not None
        session_service = InMemorySessionService()
        artifact_service = InMemoryArtifactService()
        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=database_service,
                session_service=session_service,
            )
        )
        app.dependency_overrides[get_artifact_service] = lambda: artifact_service
        app.dependency_overrides[get_classroom_orchestrator] = lambda: orchestrator
        try:
            create_resp = await async_client.post(
                "/api/v1/sessions",
                json={"scenario_id": test_scenario.id, "mode": SimulationMode.CLASSROOM.value},
                headers=authenticated_headers,
            )
            assert create_resp.status_code == 201
            run_id = create_resp.json()["id"]

            db_session.add(
                TurnIdempotency(
                    session_id=run_id,
                    turn_id="t-1",
                    status=TurnStatus.COMPLETED,
                    response_payload={"board_version": 1},
                )
            )
            db_session.add(
                InlineFeedbackRecord(
                    session_id=run_id,
                    turn_id="t-1",
                    feedback_items=["Nice probing question."],
                    status=InlineFeedbackStatus.READY,
                )
            )
            db_session.add(
                WhiteboardState(
                    session_id=run_id,
                    board_version=1,
                    elements=[{"id": "el_1", "type": "note", "text": "2x + y = 5"}],
                    freehand_strokes=[],
                )
            )
            db_session.add(
                WhiteboardHistory(
                    session_id=run_id,
                    turn_id="t-1",
                    board_version=1,
                    actor=WhiteboardActor.TEACHER,
                    ops=[],
                )
            )
            await db_session.commit()

            adk_session = await session_service.create_session(
                app_name=ADK_APP_NAME,
                user_id=str(test_user.id),
                session_id=run_id,
            )
            await session_service.append_event(
                adk_session,
                Event(author="user", content=types.Content(role="user", parts=[types.Part(text="Hello class")])),
            )
            await save_whiteboard_snapshot(
                artifact_service,
                user_id=test_user.id,
                run_id=run_id,
                turn_id="t-1",
                image_bytes=b"img-1",
                mime_type="image/webp",
            )
            await save_whiteboard_snapshot(
                artifact_service,
                user_id=test_user.id,
                run_id=run_id,
                turn_id="t-2",
                image_bytes=b"img-2",
                mime_type="image/webp",
            )

            del_resp = await async_client.delete(
                f"/api/v1/sessions/{run_id}",
                headers=authenticated_headers,
            )
            assert del_resp.status_code == 200
            body = del_resp.json()
            assert body["deleted_artifacts"] == 2
            assert body["adk_session_cleared"] is True

            assert (
                await async_client.get(f"/api/v1/sessions/{run_id}", headers=authenticated_headers)
            ).status_code == 404

            assert (
                await db_session.execute(select(SimulationSession).where(col(SimulationSession.id) == run_id))
            ).scalars().all() == []
            assert (
                await db_session.execute(select(TurnIdempotency).where(col(TurnIdempotency.session_id) == run_id))
            ).scalars().all() == []
            assert (
                await db_session.execute(
                    select(InlineFeedbackRecord).where(col(InlineFeedbackRecord.session_id) == run_id)
                )
            ).scalars().all() == []
            assert (
                await db_session.execute(select(WhiteboardState).where(col(WhiteboardState.session_id) == run_id))
            ).scalars().all() == []
            assert (
                await db_session.execute(select(WhiteboardHistory).where(col(WhiteboardHistory.session_id) == run_id))
            ).scalars().all() == []

            assert (
                await session_service.get_session(
                    app_name=ADK_APP_NAME,
                    user_id=str(test_user.id),
                    session_id=run_id,
                )
                is None
            )
            assert (
                await artifact_service.list_artifact_keys(
                    app_name=ADK_APP_NAME,
                    user_id=str(test_user.id),
                    session_id=run_id,
                )
                == []
            )
        finally:
            app.dependency_overrides.pop(get_artifact_service, None)
            app.dependency_overrides.pop(get_classroom_orchestrator, None)

    async def test_classroom_turn_cap_blocks_new_turn_but_allows_replay(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
        test_scenario: Scenario,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Completed turns still replay after hitting MAX_TURNS_PER_SESSION; new turns return 429."""
        monkeypatch.setattr(settings, "MAX_TURNS_PER_SESSION", 1)
        create_resp = await async_client.post(
            "/api/v1/sessions",
            json={
                "scenario_id": test_scenario.id,
                "mode": SimulationMode.CLASSROOM.value,
                "orchestrator_backend": OrchestratorBackend.ADK.value,
            },
            headers=authenticated_headers,
        )
        assert create_resp.status_code == 201
        run_id = create_resp.json()["id"]

        db_session.add(
            TurnIdempotency(
                session_id=run_id,
                turn_id="t-1",
                status=TurnStatus.COMPLETED,
                response_payload={
                    "board_version": 0,
                    "student_response": {
                        "student_id": "s1",
                        "student_name": "Alex",
                        "display_text_color": "blue",
                        "voice_name": "Aoede",
                        "text": "Got it!",
                        "telemetry": {"prompt_tokens": 10, "completion_tokens": 5},
                    },
                },
            )
        )
        await db_session.commit()

        replay_resp = await async_client.post(
            f"/api/v1/sessions/{run_id}/turn",
            json={"turn_id": "t-1", "teacher_text": "Hello", "include_audio": False},
            headers=authenticated_headers,
        )
        assert replay_resp.status_code == 200
        assert '"replayed": true' in replay_resp.text

        blocked_resp = await async_client.post(
            f"/api/v1/sessions/{run_id}/turn",
            json={"turn_id": "t-2", "teacher_text": "Another question", "include_audio": False},
            headers=authenticated_headers,
        )
        assert blocked_resp.status_code == 429
        assert "turn limit" in blocked_resp.json()["detail"].lower()

        leftover = (
            (
                await db_session.execute(
                    select(TurnIdempotency).where(
                        col(TurnIdempotency.session_id) == run_id,
                        col(TurnIdempotency.turn_id) == "t-2",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert leftover == []

    async def test_classroom_token_cap_blocks_new_turn(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
        test_scenario: Scenario,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """New turns return 429 once cumulative session tokens reach MAX_SESSION_TOTAL_TOKENS."""
        monkeypatch.setattr(settings, "MAX_TURNS_PER_SESSION", 50)
        monkeypatch.setattr(settings, "MAX_SESSION_TOTAL_TOKENS", 100)
        create_resp = await async_client.post(
            "/api/v1/sessions",
            json={
                "scenario_id": test_scenario.id,
                "mode": SimulationMode.CLASSROOM.value,
                "orchestrator_backend": OrchestratorBackend.ADK.value,
            },
            headers=authenticated_headers,
        )
        assert create_resp.status_code == 201
        run_id = create_resp.json()["id"]

        db_session.add(
            TurnIdempotency(
                session_id=run_id,
                turn_id="t-1",
                status=TurnStatus.COMPLETED,
                response_payload={
                    "board_version": 0,
                    "student_response": {
                        "text": "Explaining...",
                        "telemetry": {"prompt_tokens": 60, "completion_tokens": 50},
                    },
                },
            )
        )
        await db_session.commit()

        blocked_resp = await async_client.post(
            f"/api/v1/sessions/{run_id}/turn",
            json={"turn_id": "t-2", "teacher_text": "Keep going", "include_audio": False},
            headers=authenticated_headers,
        )
        assert blocked_resp.status_code == 429
        assert "token budget" in blocked_resp.json()["detail"].lower()


@pytest.mark.integration
def test_live_ws_session_cap_ends_session_cleanly(
    sync_db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """1-on-1 Live emits ``session_ended`` and closes ``4008`` when turn or token cap triggers."""
    user = User(
        email=f"cap-live-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=User.hash_password("ValidPassword123!"),
        is_approved=True,
    )
    sync_db_session.add(user)
    sync_db_session.commit()
    sync_db_session.refresh(user)

    chat_session = ChatSession(id=str(uuid.uuid4()), user_id=user.id, name="Cap Live Session")
    scenario = Scenario(
        name="Cap Live Scenario",
        description="Desc",
        overview="Overview",
        system_instructions="Instructions",
        initial_prompt="Start",
        teaching_objectives="Obj",
    )
    personality = AgentPersonality(name=f"cap-p-{uuid.uuid4().hex[:6]}", personality_description="Curious")
    sync_db_session.add(chat_session)
    sync_db_session.add(scenario)
    sync_db_session.add(personality)
    sync_db_session.commit()
    sync_db_session.refresh(scenario)
    sync_db_session.refresh(personality)

    agent = Agent(
        id=f"cap-agent-{uuid.uuid4().hex[:6]}",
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

    token = create_access_token(str(chat_session.id), token_type="session").access_token
    monkeypatch.setattr(settings, "MAX_TURNS_PER_SESSION", 1)
    monkeypatch.setattr(settings, "MAX_SESSION_TOTAL_TOKENS", 50000)

    fake_orchestrator = _CapTestLiveOrchestrator(
        frames=[LiveOutboundFrame(json_payload={"type": "turn_complete"}, token_count=20)]
    )
    app.dependency_overrides[get_live_orchestrator] = lambda: fake_orchestrator
    try:
        client = TestClient(app)
        with client.websocket_connect("/api/v1/gemini-live/ws") as ws:
            ws.send_json(
                {
                    "type": "setup",
                    "token": token,
                    "scenario_id": scenario.id,
                    "agent_id": agent.id,
                }
            )
            setup_done = ws.receive_json()
            assert setup_done["type"] == "setup_complete"
            turn_done = ws.receive_json()
            assert turn_done["type"] == "turn_complete"
            ended = ws.receive_json()
            assert ended == {"type": "session_ended", "reason": "session_cap_reached"}
            close_msg = ws.receive()
            assert close_msg["type"] == "websocket.close"
            assert close_msg["code"] == 4008
    finally:
        app.dependency_overrides.pop(get_live_orchestrator, None)
