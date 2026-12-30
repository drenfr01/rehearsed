"""Integration tests for admin API endpoints."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent, AgentPersonality
from app.models.feedback import FeedbackType
from app.models.scenario import Scenario
from app.models.session import Session as AuthSession
from app.models.simulation import SimulationSession
from app.models.user import User
from app.utils.auth import create_access_token
from tests.integration.test_api.helpers import create_agent_voice, unique_email, unique_id


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminAuth:
    """Verify admin authorization matrix across admin endpoints."""

    async def test_unauthenticated_rejected(self, async_client: AsyncClient):
        """Missing bearer token is rejected with 401."""
        response = await async_client.get("/api/v1/admin/users")
        assert response.status_code == 401

    async def test_non_admin_user_forbidden(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
    ):
        """Regular authenticated user receives 403 on admin endpoints."""
        response = await async_client.get("/api/v1/admin/users", headers=authenticated_headers)
        assert response.status_code == 403

    async def test_user_token_rejected_by_admin_endpoint(
        self,
        async_client: AsyncClient,
        test_admin_user: User,
    ):
        """Admin endpoints accept only session tokens, rejecting user tokens."""
        token = create_access_token(str(test_admin_user.id), token_type="user")
        response = await async_client.get(
            "/api/v1/admin/users",
            headers={"Authorization": f"Bearer {token.access_token}"},
        )
        assert response.status_code == 401

    async def test_malformed_token_and_deleted_session_rejected(self, async_client: AsyncClient):
        """Admin auth rejects malformed tokens and deleted sessions with uniform 401."""
        bad = await async_client.get(
            "/api/v1/admin/users",
            headers={"Authorization": "Bearer not-a-jwt"},
        )
        assert bad.status_code == 401

        missing = create_access_token("missing-admin-sess", token_type="session")
        resp = await async_client.get(
            "/api/v1/admin/users",
            headers={"Authorization": f"Bearer {missing.access_token}"},
        )
        assert resp.status_code == 401


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminUsers:
    """Test admin user management CRUD and approval flows."""

    async def test_create_and_duplicate_user(self, async_client: AsyncClient, admin_headers: dict):
        """Admin can create a user, and duplicate email returns 400."""
        email = unique_email("admuser")
        create_resp = await async_client.post(
            "/api/v1/admin/users",
            headers=admin_headers,
            json={"email": email, "password": "StrongPassword123!"},
        )
        assert create_resp.status_code == 200
        assert create_resp.json()["email"] == email

        dup_resp = await async_client.post(
            "/api/v1/admin/users",
            headers=admin_headers,
            json={"email": email, "password": "StrongPassword123!"},
        )
        assert dup_resp.status_code == 400

    async def test_list_get_and_update_user(self, async_client: AsyncClient, admin_headers: dict):
        """Admin can list, fetch, and update an existing user."""
        email = unique_email("admget")
        create_resp = await async_client.post(
            "/api/v1/admin/users",
            headers=admin_headers,
            json={"email": email, "password": "StrongPassword123!"},
        )
        user_id = create_resp.json()["id"]

        list_resp = await async_client.get("/api/v1/admin/users", headers=admin_headers)
        assert list_resp.status_code == 200
        assert any(u["id"] == user_id for u in list_resp.json())

        get_resp = await async_client.get(f"/api/v1/admin/users/{user_id}", headers=admin_headers)
        assert get_resp.status_code == 200
        assert get_resp.json()["email"] == email

        new_email = unique_email("updated")
        update_resp = await async_client.put(
            f"/api/v1/admin/users/{user_id}",
            headers=admin_headers,
            params={"email": new_email, "is_admin": True},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["email"] == new_email
        assert update_resp.json()["is_admin"] is True

    async def test_pending_and_approve_user(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        test_unauthorized_user: User,
    ):
        """Pending users appear in the pending list and can be approved."""
        pending_resp = await async_client.get("/api/v1/admin/users/pending", headers=admin_headers)
        assert pending_resp.status_code == 200
        assert any(u["id"] == test_unauthorized_user.id for u in pending_resp.json())

        approve_resp = await async_client.post(
            f"/api/v1/admin/users/{test_unauthorized_user.id}/approve",
            headers=admin_headers,
        )
        assert approve_resp.status_code == 200
        assert approve_resp.json()["is_approved"] is True

    async def test_reject_pending_user(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        test_unauthorized_user: User,
    ):
        """Admin can reject a pending user."""
        response = await async_client.post(
            f"/api/v1/admin/users/{test_unauthorized_user.id}/reject",
            headers=admin_headers,
        )
        assert response.status_code == 200

    async def test_delete_user_succeeds(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        test_unauthorized_user: User,
    ):
        """Admin deleting another user should return 200."""
        delete_resp = await async_client.delete(
            f"/api/v1/admin/users/{test_unauthorized_user.id}",
            headers=admin_headers,
        )
        assert delete_resp.status_code == 200

    async def test_delete_user_cascades_sessions_and_owned_content(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        db_session: AsyncSession,
    ):
        """Deleting a user removes their auth sessions, simulation runs, and owned content."""
        user = User(
            email=unique_email("del-cascade"),
            hashed_password=User.hash_password("StrongPass123!"),
            is_approved=True,
        )
        db_session.add(user)
        await db_session.flush()
        assert user.id is not None

        auth_sess = AuthSession(id=unique_id("sess"), user_id=user.id, name="Active")
        scenario = Scenario(
            name="Owned Scenario",
            description="d",
            overview="o",
            system_instructions="si",
            initial_prompt="ip",
            teaching_objectives="to",
            owner_id=user.id,
        )
        personality = AgentPersonality(
            name="Owned Pers",
            personality_description="desc",
            owner_id=user.id,
        )
        db_session.add_all([auth_sess, scenario, personality])
        await db_session.flush()
        assert scenario.id is not None
        assert personality.id is not None

        agent = Agent(
            id=unique_id("owned_agent"),
            name="Student",
            scenario_id=scenario.id,
            agent_personality_id=personality.id,
            owner_id=user.id,
        )
        run = SimulationSession(
            id=unique_id("simrun"),
            user_id=user.id,
            scenario_id=scenario.id,
            research_subject_id="subj_test",
            app_version="test",
            prompt_template_version="v1",
        )
        db_session.add_all([agent, run])
        await db_session.commit()

        user_id, auth_sess_id, scenario_id, agent_id, personality_id, run_id = (
            user.id,
            auth_sess.id,
            scenario.id,
            agent.id,
            personality.id,
            run.id,
        )

        resp = await async_client.delete(f"/api/v1/admin/users/{user_id}", headers=admin_headers)
        assert resp.status_code == 200
        db_session.expire_all()
        assert await db_session.get(User, user_id) is None
        assert await db_session.get(AuthSession, auth_sess_id) is None
        assert await db_session.get(Scenario, scenario_id) is None
        assert await db_session.get(Agent, agent_id) is None
        assert await db_session.get(AgentPersonality, personality_id) is None
        assert await db_session.get(SimulationSession, run_id) is None

    async def test_delete_self_returns_400(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        test_admin_user: User,
    ):
        """Admin cannot delete their own account."""
        self_del = await async_client.delete(
            f"/api/v1/admin/users/{test_admin_user.id}",
            headers=admin_headers,
        )
        assert self_del.status_code == 400

    async def test_missing_user_returns_404(self, async_client: AsyncClient, admin_headers: dict):
        """User endpoints return 404 when the target user does not exist."""
        assert (await async_client.get("/api/v1/admin/users/999999", headers=admin_headers)).status_code == 404
        assert (await async_client.delete("/api/v1/admin/users/999999", headers=admin_headers)).status_code == 404
        assert (
            await async_client.post("/api/v1/admin/users/999999/approve", headers=admin_headers)
        ).status_code == 404
        assert (await async_client.post("/api/v1/admin/users/999999/reject", headers=admin_headers)).status_code == 404
        assert (
            await async_client.put(
                "/api/v1/admin/users/999999",
                headers=admin_headers,
                params={"email": "nope@example.com"},
            )
        ).status_code == 404


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminPersonalities:
    """Test admin agent personality CRUD endpoints."""

    async def test_personality_create_read_update_delete(self, async_client: AsyncClient, admin_headers: dict):
        """Create, list, get, update, and delete global agent personalities."""
        create_resp = await async_client.post(
            "/api/v1/admin/agent-personalities",
            headers=admin_headers,
            json={
                "name": "Curious Student",
                "personality_description": "Always asks follow-up questions about math concepts.",
            },
        )
        assert create_resp.status_code == 200
        pid = create_resp.json()["id"]

        list_resp = await async_client.get("/api/v1/admin/agent-personalities", headers=admin_headers)
        assert list_resp.status_code == 200
        assert any(p["id"] == pid for p in list_resp.json())

        assert (
            await async_client.get(f"/api/v1/admin/agent-personalities/{pid}", headers=admin_headers)
        ).status_code == 200

        update_resp = await async_client.put(
            f"/api/v1/admin/agent-personalities/{pid}",
            headers=admin_headers,
            json={"name": "Very Curious Student"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "Very Curious Student"

        assert (
            await async_client.delete(f"/api/v1/admin/agent-personalities/{pid}", headers=admin_headers)
        ).status_code == 200

    async def test_personality_missing_returns_404(self, async_client: AsyncClient, admin_headers: dict):
        """Missing personality ID returns 404 on get, update, and delete."""
        assert (
            await async_client.get("/api/v1/admin/agent-personalities/999999", headers=admin_headers)
        ).status_code == 404
        assert (
            await async_client.put(
                "/api/v1/admin/agent-personalities/999999",
                headers=admin_headers,
                json={"name": "Missing"},
            )
        ).status_code == 404
        assert (
            await async_client.delete("/api/v1/admin/agent-personalities/999999", headers=admin_headers)
        ).status_code == 404


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminScenarios:
    """Test admin scenario CRUD endpoints."""

    async def test_scenario_create_read_update_delete(self, async_client: AsyncClient, admin_headers: dict):
        """Create, list, get, update, and delete global scenarios."""
        create_resp = await async_client.post(
            "/api/v1/admin/scenarios",
            headers=admin_headers,
            json={
                "name": "Fractions Lesson",
                "description": "Practice equivalent fractions with students.",
                "overview": "Middle school fractions classroom overview.",
                "system_instructions": "Simulate a classroom learning fractions.",
                "initial_prompt": "Let's compare 1/2 and 2/4.",
                "teaching_objectives": "Use visual models for fractions.",
            },
        )
        assert create_resp.status_code == 200
        sid = create_resp.json()["id"]

        list_resp = await async_client.get("/api/v1/admin/scenarios", headers=admin_headers)
        assert list_resp.status_code == 200
        assert any(s["id"] == sid for s in list_resp.json())

        assert (await async_client.get(f"/api/v1/admin/scenarios/{sid}", headers=admin_headers)).status_code == 200

        update_resp = await async_client.put(
            f"/api/v1/admin/scenarios/{sid}",
            headers=admin_headers,
            json={"name": "Fractions Lesson v2"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "Fractions Lesson v2"

        assert (await async_client.delete(f"/api/v1/admin/scenarios/{sid}", headers=admin_headers)).status_code == 200

    async def test_scenario_missing_returns_404(self, async_client: AsyncClient, admin_headers: dict):
        """Missing scenario ID returns 404 on get, update, and delete."""
        assert (await async_client.get("/api/v1/admin/scenarios/999999", headers=admin_headers)).status_code == 404
        assert (
            await async_client.put(
                "/api/v1/admin/scenarios/999999",
                headers=admin_headers,
                json={"name": "Missing"},
            )
        ).status_code == 404
        assert (await async_client.delete("/api/v1/admin/scenarios/999999", headers=admin_headers)).status_code == 404


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminAgents:
    """Test admin agent CRUD endpoints and validation errors."""

    async def test_agent_create_read_update_delete(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        db_session: AsyncSession,
        test_scenario: Scenario,
        test_agent_personality: AgentPersonality,
    ):
        """Create, list, get, update, and delete global agents with voice lookup."""
        await create_agent_voice(db_session, "Puck")
        agent_id = unique_id("adm-agent")

        create_resp = await async_client.post(
            "/api/v1/admin/agents",
            headers=admin_headers,
            json={
                "id": agent_id,
                "name": "Alex",
                "scenario_id": test_scenario.id,
                "agent_personality_id": test_agent_personality.id,
                "voice": "Puck",
                "display_text_color": "teal",
                "objective": "Understand slope",
                "instructions": "Respond briefly",
                "constraints": "Stay in character",
                "context": "Algebra 1",
            },
        )
        assert create_resp.status_code == 200
        assert create_resp.json()["voice"] == "Puck"

        list_resp = await async_client.get("/api/v1/admin/agents", headers=admin_headers)
        assert list_resp.status_code == 200
        assert any(a["id"] == agent_id for a in list_resp.json())

        assert (await async_client.get(f"/api/v1/admin/agents/{agent_id}", headers=admin_headers)).status_code == 200

        update_resp = await async_client.put(
            f"/api/v1/admin/agents/{agent_id}",
            headers=admin_headers,
            json={"name": "Alex Updated", "voice": "Puck"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "Alex Updated"

        assert (
            await async_client.delete(f"/api/v1/admin/agents/{agent_id}", headers=admin_headers)
        ).status_code == 200

    async def test_agent_missing_returns_404(self, async_client: AsyncClient, admin_headers: dict):
        """Missing agent ID returns 404 on get, update, and delete."""
        assert (
            await async_client.get("/api/v1/admin/agents/does-not-exist", headers=admin_headers)
        ).status_code == 404
        assert (
            await async_client.put(
                "/api/v1/admin/agents/missing-id",
                headers=admin_headers,
                json={"name": "Missing"},
            )
        ).status_code == 404
        assert (await async_client.delete("/api/v1/admin/agents/missing-id", headers=admin_headers)).status_code == 404

    async def test_agent_validation_errors(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        test_scenario: Scenario,
        test_agent_personality: AgentPersonality,
        test_agent: Agent,
    ):
        """Admin agent create/update rejects missing FKs and unknown voices with 404."""
        bad_scen = await async_client.post(
            "/api/v1/admin/agents",
            headers=admin_headers,
            json={
                "id": unique_id("bad-scen"),
                "name": "Bad Scen",
                "scenario_id": 999999,
                "agent_personality_id": test_agent_personality.id,
            },
        )
        assert bad_scen.status_code == 404

        bad_pers = await async_client.post(
            "/api/v1/admin/agents",
            headers=admin_headers,
            json={
                "id": unique_id("bad-pers"),
                "name": "Bad Pers",
                "scenario_id": test_scenario.id,
                "agent_personality_id": 999999,
            },
        )
        assert bad_pers.status_code == 404

        bad_voice = await async_client.put(
            f"/api/v1/admin/agents/{test_agent.id}",
            headers=admin_headers,
            json={"voice": "NonexistentVoice"},
        )
        assert bad_voice.status_code == 404

    async def test_duplicate_agent_id_returns_409_or_400(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        test_scenario: Scenario,
        test_agent_personality: AgentPersonality,
        test_agent: Agent,
    ):
        """Creating an agent with an existing ID should return 400 or 409."""
        dup = await async_client.post(
            "/api/v1/admin/agents",
            headers=admin_headers,
            json={
                "id": test_agent.id,
                "name": "Dup",
                "scenario_id": test_scenario.id,
                "agent_personality_id": test_agent_personality.id,
            },
        )
        assert dup.status_code in (400, 409)


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminFeedback:
    """Test admin feedback CRUD endpoints."""

    async def test_feedback_create_read_update_delete(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        test_scenario: Scenario,
    ):
        """Create, list, get, update, and delete global feedback configs."""
        create_resp = await async_client.post(
            "/api/v1/admin/feedback",
            headers=admin_headers,
            json={
                "feedback_type": FeedbackType.INLINE.value,
                "scenario_id": test_scenario.id,
                "objective": "Coach questioning",
                "instructions": "Encourage wait time",
                "constraints": "Keep it brief",
                "context": "Classroom math",
                "output_format": "Plain text",
            },
        )
        assert create_resp.status_code == 200
        fid = create_resp.json()["id"]

        list_resp = await async_client.get("/api/v1/admin/feedback", headers=admin_headers)
        assert list_resp.status_code == 200
        assert any(f["id"] == fid for f in list_resp.json())

        assert (await async_client.get(f"/api/v1/admin/feedback/{fid}", headers=admin_headers)).status_code == 200

        update_resp = await async_client.put(
            f"/api/v1/admin/feedback/{fid}",
            headers=admin_headers,
            json={"objective": "Updated questioning coach"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["objective"] == "Updated questioning coach"

        assert (await async_client.delete(f"/api/v1/admin/feedback/{fid}", headers=admin_headers)).status_code == 200

    async def test_feedback_missing_returns_404(self, async_client: AsyncClient, admin_headers: dict):
        """Missing feedback ID returns 404 on get, update, and delete."""
        assert (await async_client.get("/api/v1/admin/feedback/999999", headers=admin_headers)).status_code == 404
        assert (
            await async_client.put(
                "/api/v1/admin/feedback/999999",
                headers=admin_headers,
                json={"objective": "Missing"},
            )
        ).status_code == 404
        assert (await async_client.delete("/api/v1/admin/feedback/999999", headers=admin_headers)).status_code == 404
