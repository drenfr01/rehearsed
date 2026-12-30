"""Integration tests for whiteboard SSE turns, 409 conflict, artifact proxy, and research export."""

import base64
import csv
import io
import json
import uuid
import zipfile
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import pytest
from google import genai
from google.adk.artifacts import InMemoryArtifactService
from google.adk.sessions import InMemorySessionService
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import (
    get_artifact_service,
    get_classroom_orchestrator,
)
from app.core.adk.orchestrator import ADK_APP_NAME, ADKClassroomOrchestrator, ADKOrchestratorDeps
from app.core.adk.snapshot import load_turn_snapshot
from app.core.domain import TurnRequest, TurnStreamEvent, TurnStreamEventType
from app.models.agent import Agent, AgentPersonality
from app.models.feedback import Feedback, FeedbackType
from app.models.scenario import Scenario
from app.models.user import User
from app.services.database import database_service


def _parse_sse(raw_body: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_body.strip().split("\n\n"):
        if not block or block.startswith(":"):
            continue
        event_name = ""
        data_json = "{}"
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_json = line.split(":", 1)[1].strip()
        events.append((event_name, json.loads(data_json)))
    return events


class _StubWhiteboardOrchestrator:
    """Fake orchestrator capturing ``TurnRequest`` and emitting scripted whiteboard SSE events."""

    def __init__(self, *, blocked: bool = False, actions: list[dict] | None = None, fallback: bool = False) -> None:
        self.blocked = blocked
        self.actions = actions or []
        self.fallback = fallback
        self.requests: list[TurnRequest] = []
        self.session_service = InMemorySessionService()

    async def stream_turn(self, request: TurnRequest) -> AsyncIterator[TurnStreamEvent]:
        self.requests.append(request)
        if self.blocked:
            yield TurnStreamEvent(
                type=TurnStreamEventType.GUARDRAIL_BLOCKED,
                turn_id=request.turn_id,
                payload={"message": "Blocked by safety policy."},
            )
            yield TurnStreamEvent(
                type=TurnStreamEventType.DONE, turn_id=request.turn_id, payload={"status": "blocked"}
            )
            return

        yield TurnStreamEvent(
            type=TurnStreamEventType.STUDENT_RESPONSE,
            turn_id=request.turn_id,
            payload={
                "student_id": "wb-student",
                "student_name": "Vex",
                "voice_name": "Aoede",
                "text": "I added Tank 1 with 3 fish!",
                "whiteboard_actions": self.actions,
                "focused_element_id": "el_tank_1" if self.actions else None,
                "fallback_triggered": self.fallback,
                "pedagogical_flags": [],
            },
        )
        yield TurnStreamEvent(
            type=TurnStreamEventType.INLINE_FEEDBACK, turn_id=request.turn_id, payload={"items": ["Great prompt!"]}
        )
        yield TurnStreamEvent(type=TurnStreamEventType.DONE, turn_id=request.turn_id, payload={"status": "completed"})

    async def get_session_snapshot(self, run_id: str, user_id: int) -> dict:
        del run_id, user_id
        return {
            "messages": [
                {"author": "user", "text": "Show Tank 1", "metadata": {"parent_turn_id": "turn-1"}},
                {
                    "author": "wb-student",
                    "text": "I added Tank 1 with 3 fish!",
                    "metadata": {"parent_turn_id": "turn-1"},
                },
            ],
            "inline_feedback": [{"turn_id": "turn-1", "status": "ready", "items": ["Great prompt!"]}],
        }


async def _seed_wb_scenario(db_session: AsyncSession) -> Scenario:
    scenario = Scenario(
        name=f"WB Fish Tank {uuid.uuid4().hex[:6]}",
        description="Whiteboard division task",
        overview="Equal groups",
        system_instructions="Use equal groups.",
        initial_prompt="Show 12 fish in tanks.",
        teaching_objectives="Elicit grouping.",
        whiteboard_enabled=True,
        in_the_moment_feedback_enabled=True,
        initial_whiteboard_state={"elements": [], "freehand_strokes": []},
        representation_rules="Always label each tank.",
    )
    db_session.add(scenario)
    await db_session.flush()
    await db_session.refresh(scenario)

    personality = AgentPersonality(name=f"wb-p-{uuid.uuid4().hex[:6]}", personality_description="Curious")
    db_session.add(personality)
    await db_session.flush()
    await db_session.refresh(personality)

    agent = Agent(
        id=f"wb-agent-{uuid.uuid4().hex[:6]}",
        name="Vex",
        scenario_id=scenario.id,
        agent_personality_id=personality.id,
        display_text_color="teal",
        avatar_gcs_uri="",
        objective="Model division",
        instructions="Draw tanks.",
        constraints="Stay in role.",
        context="Grade 3",
    )
    fb = Feedback(
        scenario_id=scenario.id,
        feedback_type=FeedbackType.INLINE,
        objective="Coach",
        instructions="Be concise.",
        constraints="Supportive.",
        context="Grade 3",
        output_format="json",
    )
    db_session.add(agent)
    db_session.add(fb)
    await db_session.flush()
    return scenario


@pytest.mark.integration
class TestWhiteboardTurnProxyAndExport:
    """End-to-end tests for whiteboard turns, 409 conflicts, artifact proxy, and ZIP/CSV/JSON export."""

    async def test_whiteboard_turn_persists_state_artifact_and_exports_zip(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        test_user: User,
        db_session: AsyncSession,
    ) -> None:
        from app.main import app

        scenario = await _seed_wb_scenario(db_session)
        await db_session.commit()

        create_resp = await async_client.post(
            "/api/v1/sessions",
            headers=authenticated_headers,
            json={"scenario_id": scenario.id, "mode": "classroom", "orchestrator_backend": "adk"},
        )
        assert create_resp.status_code == 201
        run_id = create_resp.json()["id"]

        stub = _StubWhiteboardOrchestrator(
            actions=[{"action": "add_group", "element_id": "el_tank_1", "item_count": 3, "label": "Tank 1"}]
        )
        artifact_service = InMemoryArtifactService()
        app.dependency_overrides[get_classroom_orchestrator] = lambda: stub
        app.dependency_overrides[get_artifact_service] = lambda: artifact_service
        try:
            img_b64 = base64.b64encode(b"fake-webp-snapshot").decode("ascii")
            turn_resp = await async_client.post(
                f"/api/v1/sessions/{run_id}/turn",
                headers=authenticated_headers,
                json={
                    "turn_id": "turn-1",
                    "teacher_text": "Show Tank 1",
                    "include_audio": False,
                    "base_version": 0,
                    "board_diff": [{"action": "add_group", "element_id": "el_seed", "item_count": 2, "label": "Seed"}],
                    "freehand_strokes": [{"id": "s1", "color": "#111", "width": 3, "points": [1, 2, 3, 4]}],
                    "freehand_changed": True,
                    "focused_element_id": "el_seed",
                    "snapshot_base64": img_b64,
                    "snapshot_mime_type": "image/webp",
                },
            )
            assert turn_resp.status_code == 200
            parsed = _parse_sse(turn_resp.text)
            event_names = [name for name, _ in parsed]
            assert "whiteboard_update" in event_names
            wb_event = next(payload for name, payload in parsed if name == "whiteboard_update")
            assert wb_event["board_version"] == 2
            assert wb_event["snapshot_file"] == "turn_turn-1.webp"
            assert stub.requests[0].whiteboard is not None
            assert stub.requests[0].whiteboard.freehand_changed is True
            assert stub.requests[0].whiteboard.image_bytes == b"fake-webp-snapshot"

            # Restore via GET /whiteboard
            get_wb = await async_client.get(
                f"/api/v1/sessions/{run_id}/whiteboard",
                headers=authenticated_headers,
            )
            assert get_wb.status_code == 200
            wb_data = get_wb.json()
            assert wb_data["board_version"] == 2
            assert [el["id"] for el in wb_data["elements"]] == ["el_seed", "el_tank_1"]
            assert len(wb_data["freehand_strokes"]) == 1

            # Stale base_version returns 409 Conflict with authoritative state
            conflict = await async_client.post(
                f"/api/v1/sessions/{run_id}/turn",
                headers=authenticated_headers,
                json={"turn_id": "turn-stale", "teacher_text": "Stale", "include_audio": False, "base_version": 0},
            )
            assert conflict.status_code == 409
            assert conflict.json()["detail"]["board_version"] == 2

            # Artifact proxy returns bytes to owner and 404 for unknown turn
            art_resp = await async_client.get(
                f"/api/v1/sessions/{run_id}/artifacts/turn-1",
                headers=authenticated_headers,
            )
            assert art_resp.status_code == 200
            assert art_resp.content == b"fake-webp-snapshot"
            assert art_resp.headers["content-type"] == "image/webp"

            miss_resp = await async_client.get(
                f"/api/v1/sessions/{run_id}/artifacts/nope",
                headers=authenticated_headers,
            )
            assert miss_resp.status_code == 404

            # Paired Research Export: JSON, CSV, ZIP
            json_exp = await async_client.get(
                f"/api/v1/sessions/{run_id}/export?format=json",
                headers=authenticated_headers,
            )
            assert json_exp.status_code == 200
            exp_data = json_exp.json()
            assert exp_data["research_subject_id"].startswith("subj_")
            assert "user_id" not in exp_data
            assert test_user.email not in json.dumps(exp_data)
            assert len(exp_data["turns"]) == 2
            assert exp_data["turns"][0]["snapshot_file"] == "turn_turn-1.webp"
            assert exp_data["turns"][1]["feedback_text"] == "Great prompt!"

            csv_exp = await async_client.get(
                f"/api/v1/sessions/{run_id}/export?format=csv",
                headers=authenticated_headers,
            )
            assert csv_exp.status_code == 200
            rows = list(csv.DictReader(io.StringIO(csv_exp.text)))
            assert len(rows) == 2

            zip_exp = await async_client.get(
                f"/api/v1/sessions/{run_id}/export?format=zip",
                headers=authenticated_headers,
            )
            assert zip_exp.status_code == 200
            with zipfile.ZipFile(io.BytesIO(zip_exp.content), "r") as zf:
                names = set(zf.namelist())
                assert {"export.json", "turns.csv", "artifacts/turn_turn-1.webp"}.issubset(names)
                assert zf.read("artifacts/turn_turn-1.webp") == b"fake-webp-snapshot"
        finally:
            app.dependency_overrides.pop(get_classroom_orchestrator, None)
            app.dependency_overrides.pop(get_artifact_service, None)

    async def test_blocked_turn_does_not_mutate_board_and_gcs_failure_degrades_gracefully(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
    ) -> None:
        from app.main import app

        scenario = await _seed_wb_scenario(db_session)
        await db_session.commit()
        run_id = (
            await async_client.post(
                "/api/v1/sessions",
                headers=authenticated_headers,
                json={"scenario_id": scenario.id, "mode": "classroom", "orchestrator_backend": "adk"},
            )
        ).json()["id"]

        blocked_stub = _StubWhiteboardOrchestrator(blocked=True)
        broken_artifacts = AsyncMock(spec=InMemoryArtifactService)
        broken_artifacts.save_artifact.side_effect = RuntimeError("bucket down")
        app.dependency_overrides[get_classroom_orchestrator] = lambda: blocked_stub
        app.dependency_overrides[get_artifact_service] = lambda: broken_artifacts
        try:
            resp = await async_client.post(
                f"/api/v1/sessions/{run_id}/turn",
                headers=authenticated_headers,
                json={
                    "turn_id": "turn-blocked",
                    "teacher_text": "bad prompt",
                    "include_audio": False,
                    "base_version": 0,
                    "board_diff": [{"action": "add_group", "item_count": 3, "label": "Should not commit"}],
                },
            )
            parsed = _parse_sse(resp.text)
            blocked_ev = next(payload for name, payload in parsed if name == "guardrail_blocked")
            assert blocked_ev["board_version"] == 0
            wb = (
                await async_client.get(f"/api/v1/sessions/{run_id}/whiteboard", headers=authenticated_headers)
            ).json()
            assert wb["board_version"] == 0
            assert wb["elements"] == []

            ok_stub = _StubWhiteboardOrchestrator(actions=[])
            app.dependency_overrides[get_classroom_orchestrator] = lambda: ok_stub
            img_b64 = base64.b64encode(b"img").decode("ascii")
            resp2 = await async_client.post(
                f"/api/v1/sessions/{run_id}/turn",
                headers=authenticated_headers,
                json={
                    "turn_id": "turn-degraded",
                    "teacher_text": "draw",
                    "include_audio": False,
                    "base_version": 0,
                    "freehand_changed": True,
                    "snapshot_base64": img_b64,
                },
            )
            parsed2 = _parse_sse(resp2.text)
            assert any(
                name == "warning" and payload.get("code") == "artifact_upload_unavailable" for name, payload in parsed2
            )
        finally:
            app.dependency_overrides.pop(get_classroom_orchestrator, None)
            app.dependency_overrides.pop(get_artifact_service, None)

    async def test_artifact_proxy_denies_other_user(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        admin_headers: dict[str, str],
        db_session: AsyncSession,
    ) -> None:
        scenario = await _seed_wb_scenario(db_session)
        await db_session.commit()
        run_id = (
            await async_client.post(
                "/api/v1/sessions",
                headers=authenticated_headers,
                json={"scenario_id": scenario.id, "mode": "classroom", "orchestrator_backend": "adk"},
            )
        ).json()["id"]

        denied = await async_client.get(f"/api/v1/sessions/{run_id}/artifacts/turn-1", headers=admin_headers)
        assert denied.status_code == 403

    async def test_orchestrator_tier1_retry_and_dialogue_fallback(
        self,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        assert test_user.id is not None
        scenario = await _seed_wb_scenario(db_session)
        await db_session.commit()

        fake_client = MagicMock(spec=genai.Client)
        fake_client.aio = MagicMock()
        fake_client.aio.models = MagicMock()
        fake_response = MagicMock()
        fake_response.text = "not valid json either"
        fake_client.aio.models.generate_content = AsyncMock(return_value=fake_response)

        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=database_service,
                session_service=InMemorySessionService(),
                genai_client=fake_client,
            )
        )
        assert scenario.id is not None
        turn_req = TurnRequest(run_id="r-fb", user_id=test_user.id, scenario_id=scenario.id, turn_id="t-fb")
        snapshot = await load_turn_snapshot(database_service, turn_req)
        dialogue, meta = await orchestrator._finalize_whiteboard_reply(
            raw_reply='{"dialogue": "I tried drawing it!", "whiteboard_actions": [{"action": "erase", "element_id": "missing"}]}',
            request=turn_req,
            snapshot=snapshot,
            client=fake_client,
        )
        assert dialogue == "I tried drawing it!"
        assert meta is not None and meta.fallback_triggered is True
        assert meta.actions == []
        assert fake_client.aio.models.generate_content.await_count == 1
        assert ADK_APP_NAME == "rehearsed_classroom"

    async def test_mid_flight_tx2_conflict_emits_whiteboard_conflict_sse_event(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
    ) -> None:
        """If board_version advances during LLM inference, SSE emits whiteboard_conflict (not update)."""
        from app.core.whiteboard.schemas import WhiteboardAction, WhiteboardActionType
        from app.main import app
        from app.services.database.simulation_session import TeacherBoardUpdate

        scenario = await _seed_wb_scenario(db_session)
        await db_session.commit()
        run_id = (
            await async_client.post(
                "/api/v1/sessions",
                headers=authenticated_headers,
                json={"scenario_id": scenario.id, "mode": "classroom", "orchestrator_backend": "adk"},
            )
        ).json()["id"]

        class _RacingOrchestrator(_StubWhiteboardOrchestrator):
            async def stream_turn(self, request: TurnRequest) -> AsyncIterator[TurnStreamEvent]:
                async with database_service.unit_of_work() as uow:
                    await uow.simulation_sessions.commit_board_turn(
                        request.run_id,
                        teacher_update=TeacherBoardUpdate(
                            turn_id="other-tab",
                            base_version=0,
                            board_diff=[
                                WhiteboardAction(
                                    action=WhiteboardActionType.ADD_GROUP,
                                    element_id="el_other",
                                    item_count=5,
                                    label="Other Tab",
                                )
                            ],
                            freehand_strokes=None,
                            focused_element_id=None,
                        ),
                    )
                async for ev in super().stream_turn(request):
                    yield ev

        app.dependency_overrides[get_classroom_orchestrator] = lambda: _RacingOrchestrator(actions=[])
        app.dependency_overrides[get_artifact_service] = lambda: InMemoryArtifactService()
        try:
            resp = await async_client.post(
                f"/api/v1/sessions/{run_id}/turn",
                headers=authenticated_headers,
                json={
                    "turn_id": "turn-race",
                    "teacher_text": "My edit",
                    "include_audio": False,
                    "base_version": 0,
                    "board_diff": [{"action": "add_group", "element_id": "el_mine", "item_count": 2, "label": "Mine"}],
                },
            )
            assert resp.status_code == 200
            parsed = _parse_sse(resp.text)
            event_names = [name for name, _ in parsed]
            assert "whiteboard_conflict" in event_names
            assert "whiteboard_update" not in event_names
            conflict_payload = next(p for name, p in parsed if name == "whiteboard_conflict")
            assert conflict_payload["board_version"] == 1
            assert [el["id"] for el in conflict_payload["elements"]] == ["el_other"]
        finally:
            app.dependency_overrides.pop(get_classroom_orchestrator, None)
            app.dependency_overrides.pop(get_artifact_service, None)

    async def test_blank_whiteboard_turn_still_builds_narrated_context(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
    ) -> None:
        """Whiteboard-enabled sessions pass a narrated blank WhiteboardContext even with no ops."""
        from app.main import app

        scenario = await _seed_wb_scenario(db_session)
        await db_session.commit()
        run_id = (
            await async_client.post(
                "/api/v1/sessions",
                headers=authenticated_headers,
                json={"scenario_id": scenario.id, "mode": "classroom", "orchestrator_backend": "adk"},
            )
        ).json()["id"]

        stub = _StubWhiteboardOrchestrator(actions=[])
        app.dependency_overrides[get_classroom_orchestrator] = lambda: stub
        app.dependency_overrides[get_artifact_service] = lambda: InMemoryArtifactService()
        try:
            resp = await async_client.post(
                f"/api/v1/sessions/{run_id}/turn",
                headers=authenticated_headers,
                json={
                    "turn_id": "turn-blank-wb",
                    "teacher_text": "Let's look at the blank board.",
                    "include_audio": False,
                    "base_version": 0,
                },
            )
            assert resp.status_code == 200
            assert stub.requests[0].whiteboard is not None
            assert stub.requests[0].whiteboard.narrated_board == "Board has no structured elements yet."
            assert stub.requests[0].whiteboard.current_elements == []
        finally:
            app.dependency_overrides.pop(get_classroom_orchestrator, None)
            app.dependency_overrides.pop(get_artifact_service, None)

    async def test_get_whiteboard_returns_default_without_creating_row_when_missing(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
    ) -> None:
        """GET /whiteboard returns an empty v0 default without mutating DB when no row exists."""
        from app.models.simulation import WhiteboardState

        scenario = await _seed_wb_scenario(db_session)
        scenario.whiteboard_enabled = False
        await db_session.commit()
        run_id = (
            await async_client.post(
                "/api/v1/sessions",
                headers=authenticated_headers,
                json={"scenario_id": scenario.id, "mode": "classroom", "orchestrator_backend": "adk"},
            )
        ).json()["id"]

        resp = await async_client.get(
            f"/api/v1/sessions/{run_id}/whiteboard",
            headers=authenticated_headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["run_id"] == run_id
        assert body["board_version"] == 0
        assert body["elements"] == []
        assert body["freehand_strokes"] == []
        assert body["narrated_board"] == "Board has no structured elements yet."

        assert await db_session.get(WhiteboardState, run_id) is None
