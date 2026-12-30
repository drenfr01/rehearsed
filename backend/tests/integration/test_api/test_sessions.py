"""Integration tests for /api/v1/sessions simulation practice run endpoints."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.config import compute_research_subject_id, settings
from app.models.agent import Agent
from app.models.agent_llm_config import AgentLlmConfig, AgentType, ThinkingLevel
from app.models.feedback import Feedback, FeedbackType
from app.models.llm_model import LlmModel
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
from app.services.database.simulation_session import SimulationSessionRepository
from app.utils.auth import create_access_token


async def _create_user_headers(db_session: AsyncSession, prefix: str) -> tuple[User, dict[str, str]]:
    """Create an approved user, login session, and Bearer auth headers."""
    user = User(
        email=f"{prefix}-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=User.hash_password("ValidPassword123!"),
        is_approved=True,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)

    chat_session = ChatSession(id=str(uuid.uuid4()), user_id=user.id, name=f"{prefix} session")
    db_session.add(chat_session)
    await db_session.commit()

    token = create_access_token(chat_session.id, token_type="session")
    return user, {"Authorization": f"Bearer {token.access_token}"}


async def _seed_llm_config_for_snapshot(db_session: AsyncSession) -> None:
    """Ensure LLM model and student_agent config exist so resolved_llm_config is populated."""
    result = await db_session.execute(select(LlmModel).where(col(LlmModel.name) == "gemini-helium"))
    model = result.scalars().first()
    if model is None:
        model = LlmModel(name="gemini-helium")
        db_session.add(model)
        await db_session.flush()

    cfg_result = await db_session.execute(
        select(AgentLlmConfig).where(col(AgentLlmConfig.agent_type) == AgentType.STUDENT_AGENT)
    )
    if cfg_result.scalars().first() is None:
        db_session.add(
            AgentLlmConfig(
                agent_type=AgentType.STUDENT_AGENT,
                llm_model_id=model.id,
                thinking_level=ThinkingLevel.LOW,
            )
        )
    await db_session.commit()


@pytest.mark.integration
@pytest.mark.asyncio
class TestSimulationSessionsApi:
    """Behavioral tests for simulation session CRUD, snapshotting, authZ, and cascades."""

    async def test_unauthenticated_requests_return_401(self, async_client: AsyncClient, test_scenario: Scenario):
        """All /sessions endpoints require valid authentication."""
        assert (await async_client.post("/api/v1/sessions", json={"scenario_id": test_scenario.id})).status_code == 401
        assert (await async_client.get("/api/v1/sessions")).status_code == 401
        assert (await async_client.get("/api/v1/sessions/missing-id")).status_code == 401
        assert (await async_client.delete("/api/v1/sessions/missing-id")).status_code == 401

    async def test_create_session_snapshots_scenario_agents_feedback_and_llm_config(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
        test_user: User,
        test_scenario: Scenario,
        test_agent: Agent,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """POST /sessions creates a run with frozen snapshots, provenance fields, and whiteboard state."""
        assert test_user.id is not None
        monkeypatch.setattr(settings, "ALLOW_ADK_ORCHESTRATOR", True)
        await _seed_llm_config_for_snapshot(db_session)

        test_scenario.whiteboard_enabled = True
        test_scenario.in_the_moment_feedback_enabled = True
        test_scenario.initial_whiteboard_state = {"elements": [{"id": "n1", "type": "note", "text": "1/2"}]}
        test_scenario.representation_rules = "Use fraction strips"
        db_session.add(test_scenario)

        fb = Feedback(
            feedback_type=FeedbackType.INLINE,
            scenario_id=test_scenario.id,
            objective="Check student reasoning",
            instructions="Prompt gently",
            constraints="Keep brief",
            context="Math lesson",
        )
        db_session.add(fb)
        await db_session.commit()

        resp = await async_client.post(
            "/api/v1/sessions",
            headers=authenticated_headers,
            json={
                "scenario_id": test_scenario.id,
                "mode": SimulationMode.ONE_ON_ONE.value,
                "orchestrator_backend": OrchestratorBackend.ADK.value,
            },
        )
        assert resp.status_code == 201
        body = resp.json()

        assert body["user_id"] == test_user.id
        assert body["scenario_id"] == test_scenario.id
        assert body["mode"] == "one_on_one"
        assert body["orchestrator_backend"] == "adk"
        assert body["research_subject_id"] == compute_research_subject_id(test_user.id)
        assert str(test_user.id) != body["research_subject_id"]
        assert body["app_version"] == settings.APP_VERSION
        assert body["prompt_template_version"] == settings.PROMPT_TEMPLATE_VERSION

        snap = body["scenario_snapshot"]
        assert snap["scenario"]["id"] == test_scenario.id
        assert snap["scenario"]["whiteboard_enabled"] is True
        assert snap["scenario"]["representation_rules"] == "Use fraction strips"
        assert [a["id"] for a in snap["agents"]] == [test_agent.id]
        assert snap["feedback"]["inline"]["feedback_type"] == "inline"
        assert snap["feedback"]["summary"] is None

        assert body["resolved_llm_config"]["student_agent"]["model_name"] == "gemini-helium"
        assert body["resolved_llm_config"]["student_agent"]["thinking_level"] == "low"

        wb_result = await db_session.execute(
            select(WhiteboardState).where(col(WhiteboardState.session_id) == body["id"])
        )
        wb_state = wb_result.scalars().first()
        assert wb_state is not None
        assert wb_state.board_version == 0
        assert wb_state.elements == [{"id": "n1", "type": "note", "text": "1/2"}]

    async def test_create_session_without_whiteboard_skips_whiteboard_state(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
        test_scenario: Scenario,
    ):
        """WhiteboardState row is omitted when scenario.whiteboard_enabled is False."""
        test_scenario.whiteboard_enabled = False
        db_session.add(test_scenario)
        await db_session.commit()

        resp = await async_client.post(
            "/api/v1/sessions",
            headers=authenticated_headers,
            json={"scenario_id": test_scenario.id},
        )
        assert resp.status_code == 201
        run_id = resp.json()["id"]

        wb_result = await db_session.execute(select(WhiteboardState).where(col(WhiteboardState.session_id) == run_id))
        assert wb_result.scalars().first() is None

    async def test_list_get_and_delete_session_cascades_children(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
        test_scenario: Scenario,
    ):
        """GET lists/fetches owned runs and DELETE cascades child records."""
        test_scenario.whiteboard_enabled = True
        db_session.add(test_scenario)
        await db_session.commit()

        create_resp = await async_client.post(
            "/api/v1/sessions",
            headers=authenticated_headers,
            json={"scenario_id": test_scenario.id},
        )
        assert create_resp.status_code == 201
        run_id = create_resp.json()["id"]

        # Seed child rows referencing simulation_session.id
        db_session.add_all(
            [
                TurnIdempotency(session_id=run_id, turn_id="t1", status=TurnStatus.COMPLETED),
                InlineFeedbackRecord(
                    session_id=run_id,
                    turn_id="t1",
                    feedback_items=["Nice wait time"],
                    status=InlineFeedbackStatus.READY,
                ),
                WhiteboardHistory(
                    session_id=run_id,
                    turn_id="t1",
                    board_version=1,
                    actor=WhiteboardActor.TEACHER,
                    ops=[{"op": "add"}],
                ),
            ]
        )
        await db_session.commit()

        listed = await async_client.get("/api/v1/sessions", headers=authenticated_headers)
        assert listed.status_code == 200
        assert any(r["id"] == run_id for r in listed.json())

        fetched = await async_client.get(f"/api/v1/sessions/{run_id}", headers=authenticated_headers)
        assert fetched.status_code == 200
        assert fetched.json()["id"] == run_id

        deleted = await async_client.delete(f"/api/v1/sessions/{run_id}", headers=authenticated_headers)
        assert deleted.status_code == 200

        after_get = await async_client.get(f"/api/v1/sessions/{run_id}", headers=authenticated_headers)
        assert after_get.status_code == 404

        for model in (TurnIdempotency, InlineFeedbackRecord, WhiteboardState, WhiteboardHistory):
            result = await db_session.execute(select(model).where(col(model.session_id) == run_id))
            assert result.scalars().all() == []

    async def test_cross_tenant_access_and_missing_scenario_errors(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_scenario: Scenario,
    ):
        """Users cannot read/delete another user's runs or create runs on another user's private scenario."""
        owner, owner_headers = await _create_user_headers(db_session, "sim-owner")
        _, other_headers = await _create_user_headers(db_session, "sim-other")

        private_scenario = Scenario(
            name="Private Run Scenario",
            description="Private",
            overview="Private",
            system_instructions="Private",
            initial_prompt="Hi",
            teaching_objectives="Obj",
            owner_id=owner.id,
        )
        db_session.add(private_scenario)
        await db_session.commit()
        await db_session.refresh(private_scenario)

        # Missing scenario -> 404
        assert (
            await async_client.post(
                "/api/v1/sessions",
                headers=owner_headers,
                json={"scenario_id": 999999},
            )
        ).status_code == 404

        # Private scenario owned by another user -> 403
        assert (
            await async_client.post(
                "/api/v1/sessions",
                headers=other_headers,
                json={"scenario_id": private_scenario.id},
            )
        ).status_code == 403

        create_resp = await async_client.post(
            "/api/v1/sessions",
            headers=owner_headers,
            json={"scenario_id": test_scenario.id},
        )
        assert create_resp.status_code == 201
        run_id = create_resp.json()["id"]

        assert (await async_client.get(f"/api/v1/sessions/{run_id}", headers=other_headers)).status_code == 403
        assert (await async_client.delete(f"/api/v1/sessions/{run_id}", headers=other_headers)).status_code == 403
        assert (await async_client.get("/api/v1/sessions/does-not-exist", headers=owner_headers)).status_code == 404
        assert (await async_client.delete("/api/v1/sessions/does-not-exist", headers=owner_headers)).status_code == 404

    async def test_two_concurrent_runs_same_user_different_scenarios(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        db_session: AsyncSession,
        test_scenario: Scenario,
    ):
        """A single user can open two independent simulation runs on different scenarios (two-tab support)."""
        second_scenario = Scenario(
            name="Second Scenario",
            description="Second",
            overview="Second",
            system_instructions="Second",
            initial_prompt="Hi 2",
            teaching_objectives="Obj 2",
        )
        db_session.add(second_scenario)
        await db_session.commit()
        await db_session.refresh(second_scenario)

        run_1 = await async_client.post(
            "/api/v1/sessions",
            headers=authenticated_headers,
            json={"scenario_id": test_scenario.id},
        )
        run_2 = await async_client.post(
            "/api/v1/sessions",
            headers=authenticated_headers,
            json={"scenario_id": second_scenario.id},
        )
        assert run_1.status_code == 201
        assert run_2.status_code == 201

        id_1, id_2 = run_1.json()["id"], run_2.json()["id"]
        assert id_1 != id_2
        assert run_1.json()["scenario_id"] == test_scenario.id
        assert run_2.json()["scenario_id"] == second_scenario.id

        listed = await async_client.get("/api/v1/sessions", headers=authenticated_headers)
        returned_ids = {r["id"] for r in listed.json()}
        assert {id_1, id_2}.issubset(returned_ids)

    async def test_langgraph_backend_rejected_on_create(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        test_scenario: Scenario,
    ):
        """Retired langgraph backend cannot be selected on new simulation runs; default is adk."""
        rejected = await async_client.post(
            "/api/v1/sessions",
            headers=authenticated_headers,
            json={
                "scenario_id": test_scenario.id,
                "orchestrator_backend": OrchestratorBackend.LANGGRAPH.value,
            },
        )
        assert rejected.status_code == 400
        assert "retired" in rejected.json()["detail"].lower()

        default_resp = await async_client.post(
            "/api/v1/sessions",
            headers=authenticated_headers,
            json={"scenario_id": test_scenario.id},
        )
        assert default_resp.status_code == 201
        assert default_resp.json()["orchestrator_backend"] == OrchestratorBackend.ADK.value

    async def test_list_sessions_paginates_and_omits_heavy_snapshots(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        test_scenario: Scenario,
    ):
        """GET /sessions supports limit/offset pagination and returns lightweight summary DTOs."""
        for _ in range(3):
            resp = await async_client.post(
                "/api/v1/sessions",
                headers=authenticated_headers,
                json={"scenario_id": test_scenario.id},
            )
            assert resp.status_code == 201

        page_1 = await async_client.get("/api/v1/sessions?limit=2&offset=0", headers=authenticated_headers)
        page_2 = await async_client.get("/api/v1/sessions?limit=2&offset=2", headers=authenticated_headers)
        assert page_1.status_code == 200
        assert page_2.status_code == 200
        assert len(page_1.json()) == 2
        assert len(page_2.json()) == 1
        assert "scenario_snapshot" not in page_1.json()[0]
        assert "resolved_llm_config" not in page_1.json()[0]

    async def test_deleting_user_cascades_and_deleting_scenario_preserves_run_snapshot(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict[str, str],
        admin_headers: dict[str, str],
        db_session: AsyncSession,
        test_user: User,
        test_scenario: Scenario,
    ):
        """Deleting a scenario nulls scenario_id (keeping snapshot); deleting a user cascades runs."""
        create_resp = await async_client.post(
            "/api/v1/sessions",
            headers=authenticated_headers,
            json={"scenario_id": test_scenario.id},
        )
        assert create_resp.status_code == 201
        run_id = create_resp.json()["id"]

        await db_session.delete(test_scenario)
        await db_session.commit()

        preserved = await db_session.get(SimulationSession, run_id)
        assert preserved is not None
        assert preserved.scenario_id is None
        assert preserved.scenario_snapshot["scenario"]["name"] == "Test Scenario"

        del_user_resp = await async_client.delete(f"/api/v1/admin/users/{test_user.id}", headers=admin_headers)
        assert del_user_resp.status_code == 200

        db_session.expire_all()
        assert await db_session.get(SimulationSession, run_id) is None

    async def test_malformed_initial_whiteboard_state_validation_and_guard(
        self,
        async_client: AsyncClient,
        admin_headers: dict[str, str],
        db_session: AsyncSession,
        test_user: User,
        test_scenario: Scenario,
    ):
        """Scenario creation rejects malformed initial_whiteboard_state; repo guard normalizes bad JSON."""
        base_payload = {
            "name": "Whiteboard Test Scenario",
            "description": "A valid scenario description.",
            "overview": "A valid scenario overview.",
            "system_instructions": "Valid system instructions.",
            "initial_prompt": "Hello class!",
            "teaching_objectives": "Validate whiteboard state",
        }
        null_elements = await async_client.post(
            "/api/v1/admin/scenarios",
            headers=admin_headers,
            json={**base_payload, "initial_whiteboard_state": {"elements": None}},
        )
        assert null_elements.status_code == 422

        string_elements = await async_client.post(
            "/api/v1/admin/scenarios",
            headers=admin_headers,
            json={**base_payload, "initial_whiteboard_state": {"elements": "not-a-list"}},
        )
        assert string_elements.status_code == 422

        run = SimulationSession(
            id=str(uuid.uuid4()),
            user_id=test_user.id,
            scenario_id=test_scenario.id,
            mode=SimulationMode.CLASSROOM,
            scenario_snapshot={},
            orchestrator_backend=OrchestratorBackend.LANGGRAPH,
            research_subject_id=compute_research_subject_id(test_user.id),
            app_version="test",
            prompt_template_version="v1",
            resolved_llm_config={},
        )
        db_session.add(run)
        await db_session.flush()
        state = await SimulationSessionRepository(db_session).init_whiteboard_state(
            run.id,
            {"elements": None, "freehand_strokes": "bad"},
        )
        assert state.elements == []
        assert state.freehand_strokes == []
