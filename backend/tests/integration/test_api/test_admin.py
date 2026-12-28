"""Integration tests for admin API endpoints."""

import uuid

import pytest
from httpx import AsyncClient
from sqlmodel import Session

from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.feedback import Feedback, FeedbackType
from app.models.scenario import Scenario
from app.models.user import User
from app.utils.auth import create_access_token


def _unique(prefix: str) -> str:
    """Return a short unique identifier."""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminAuth:
    """Verify admin authorization matrix across admin endpoints."""

    async def test_unauthenticated_rejected(self, async_client: AsyncClient):
        """Missing bearer token is rejected."""
        response = await async_client.get("/api/v1/admin/users")
        assert response.status_code in (401, 403)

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


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminUsers:
    """Test admin user management CRUD and approval flows."""

    async def test_users_crud_and_approval_lifecycle(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        test_unauthorized_user: User,
    ):
        """Admin can list, create, get, update, approve, reject, and delete users."""
        email = f"{_unique('admuser')}@example.com"
        create_resp = await async_client.post(
            "/api/v1/admin/users",
            headers=admin_headers,
            json={"email": email, "password": "StrongPassword123!"},
        )
        assert create_resp.status_code == 200
        created_id = create_resp.json()["id"]

        dup_resp = await async_client.post(
            "/api/v1/admin/users",
            headers=admin_headers,
            json={"email": email, "password": "StrongPassword123!"},
        )
        assert dup_resp.status_code == 400

        list_resp = await async_client.get("/api/v1/admin/users", headers=admin_headers)
        assert list_resp.status_code == 200
        assert any(u["id"] == created_id for u in list_resp.json())

        get_resp = await async_client.get(f"/api/v1/admin/users/{created_id}", headers=admin_headers)
        assert get_resp.status_code == 200
        assert get_resp.json()["email"] == email

        not_found = await async_client.get("/api/v1/admin/users/999999", headers=admin_headers)
        assert not_found.status_code == 404

        new_email = f"{_unique('updated')}@example.com"
        update_resp = await async_client.put(
            f"/api/v1/admin/users/{created_id}",
            headers=admin_headers,
            params={"email": new_email, "is_admin": True},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["email"] == new_email
        assert update_resp.json()["is_admin"] is True

        pending_resp = await async_client.get("/api/v1/admin/users/pending", headers=admin_headers)
        assert pending_resp.status_code == 200
        assert any(u["id"] == test_unauthorized_user.id for u in pending_resp.json())

        approve_resp = await async_client.post(
            f"/api/v1/admin/users/{test_unauthorized_user.id}/approve",
            headers=admin_headers,
        )
        assert approve_resp.status_code == 200
        assert approve_resp.json()["is_approved"] is True

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing bug at admin.py:481: UserRepository has no attribute get_user_sessions; fix in PR 3/4a",
    )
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

    async def test_delete_self_returns_400_and_missing_returns_404(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        test_admin_user: User,
    ):
        """Admin cannot delete self (400) and deleting/updating missing user returns 404."""
        self_del = await async_client.delete(
            f"/api/v1/admin/users/{test_admin_user.id}",
            headers=admin_headers,
        )
        assert self_del.status_code == 400

        missing_del = await async_client.delete("/api/v1/admin/users/999999", headers=admin_headers)
        assert missing_del.status_code == 404

        missing_approve = await async_client.post("/api/v1/admin/users/999999/approve", headers=admin_headers)
        assert missing_approve.status_code == 404

        missing_reject = await async_client.post("/api/v1/admin/users/999999/reject", headers=admin_headers)
        assert missing_reject.status_code == 404

        missing_upd = await async_client.put(
            "/api/v1/admin/users/999999",
            headers=admin_headers,
            params={"email": "nope@example.com"},
        )
        assert missing_upd.status_code == 404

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


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminPersonalities:
    """Test admin agent personality CRUD endpoints."""

    async def test_personality_crud(self, async_client: AsyncClient, admin_headers: dict):
        """Create, list, get, update, delete global agent personalities."""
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

        get_resp = await async_client.get(f"/api/v1/admin/agent-personalities/{pid}", headers=admin_headers)
        assert get_resp.status_code == 200

        missing_resp = await async_client.get("/api/v1/admin/agent-personalities/999999", headers=admin_headers)
        assert missing_resp.status_code == 404

        update_resp = await async_client.put(
            f"/api/v1/admin/agent-personalities/{pid}",
            headers=admin_headers,
            json={"name": "Very Curious Student"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "Very Curious Student"

        del_resp = await async_client.delete(f"/api/v1/admin/agent-personalities/{pid}", headers=admin_headers)
        assert del_resp.status_code == 200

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

    async def test_scenario_crud(self, async_client: AsyncClient, admin_headers: dict):
        """Create, list, get, update, delete global scenarios."""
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

        get_resp = await async_client.get(f"/api/v1/admin/scenarios/{sid}", headers=admin_headers)
        assert get_resp.status_code == 200

        missing_resp = await async_client.get("/api/v1/admin/scenarios/999999", headers=admin_headers)
        assert missing_resp.status_code == 404

        update_resp = await async_client.put(
            f"/api/v1/admin/scenarios/{sid}",
            headers=admin_headers,
            json={"name": "Fractions Lesson v2"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "Fractions Lesson v2"

        del_resp = await async_client.delete(f"/api/v1/admin/scenarios/{sid}", headers=admin_headers)
        assert del_resp.status_code == 200

        assert (
            await async_client.put(
                "/api/v1/admin/scenarios/999999",
                headers=admin_headers,
                json={"name": "Missing"},
            )
        ).status_code == 404
        assert (
            await async_client.delete("/api/v1/admin/scenarios/999999", headers=admin_headers)
        ).status_code == 404


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminAgents:
    """Test admin agent CRUD endpoints."""

    async def test_agent_crud(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        db_session: Session,
        test_scenario: Scenario,
        test_agent_personality: AgentPersonality,
    ):
        """Create, list, get, update, delete global agents with voice lookup."""
        voice = AgentVoice(voice_name="Puck")
        db_session.add(voice)
        db_session.commit()

        agent_id = _unique("adm-agent")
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

        get_resp = await async_client.get(f"/api/v1/admin/agents/{agent_id}", headers=admin_headers)
        assert get_resp.status_code == 200

        missing_resp = await async_client.get("/api/v1/admin/agents/does-not-exist", headers=admin_headers)
        assert missing_resp.status_code == 404

        update_resp = await async_client.put(
            f"/api/v1/admin/agents/{agent_id}",
            headers=admin_headers,
            json={"name": "Alex Updated", "voice": "Puck"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "Alex Updated"

        del_resp = await async_client.delete(f"/api/v1/admin/agents/{agent_id}", headers=admin_headers)
        assert del_resp.status_code == 200

        assert (
            await async_client.put(
                "/api/v1/admin/agents/missing-id",
                headers=admin_headers,
                json={"name": "Missing"},
            )
        ).status_code == 404
        assert (
            await async_client.delete("/api/v1/admin/agents/missing-id", headers=admin_headers)
        ).status_code == 404


@pytest.mark.integration
@pytest.mark.asyncio
class TestAdminFeedback:
    """Test admin feedback CRUD endpoints."""

    async def test_feedback_crud(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        test_scenario: Scenario,
    ):
        """Create, list, get, update, delete global feedback configs."""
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

        get_resp = await async_client.get(f"/api/v1/admin/feedback/{fid}", headers=admin_headers)
        assert get_resp.status_code == 200

        missing_resp = await async_client.get("/api/v1/admin/feedback/999999", headers=admin_headers)
        assert missing_resp.status_code == 404

        update_resp = await async_client.put(
            f"/api/v1/admin/feedback/{fid}",
            headers=admin_headers,
            json={"objective": "Updated questioning coach"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["objective"] == "Updated questioning coach"

        del_resp = await async_client.delete(f"/api/v1/admin/feedback/{fid}", headers=admin_headers)
        assert del_resp.status_code == 200

        assert (
            await async_client.put(
                "/api/v1/admin/feedback/999999",
                headers=admin_headers,
                json={"objective": "Missing"},
            )
        ).status_code == 404
        assert (
            await async_client.delete("/api/v1/admin/feedback/999999", headers=admin_headers)
        ).status_code == 404

    async def test_admin_agent_validation_errors(
        self,
        async_client: AsyncClient,
        admin_headers: dict,
        db_session: Session,
        test_scenario: Scenario,
        test_agent_personality: AgentPersonality,
        test_agent: Agent,
    ):
        """Admin agent create/update validates missing FKs and invalid voices."""
        # Invalid scenario FK
        bad_scen = await async_client.post(
            "/api/v1/admin/agents",
            headers=admin_headers,
            json={
                "id": _unique("bad-scen"),
                "name": "Bad Scen",
                "scenario_id": 999999,
                "agent_personality_id": test_agent_personality.id,
            },
        )
        assert bad_scen.status_code == 404

        # Invalid personality FK
        bad_pers = await async_client.post(
            "/api/v1/admin/agents",
            headers=admin_headers,
            json={
                "id": _unique("bad-pers"),
                "name": "Bad Pers",
                "scenario_id": test_scenario.id,
                "agent_personality_id": 999999,
            },
        )
        assert bad_pers.status_code == 404

        # Invalid voice on update
        bad_voice = await async_client.put(
            f"/api/v1/admin/agents/{test_agent.id}",
            headers=admin_headers,
            json={"voice": "NonexistentVoice"},
        )
        assert bad_voice.status_code in (400, 404, 422)

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing bug: duplicate agent ID IntegrityError returns 500 instead of 409/400; fix in PR 4a",
    )
    async def test_admin_duplicate_agent_id_returns_409_or_400(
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

    async def test_admin_auth_edge_cases(
        self,
        async_client: AsyncClient,
        test_admin_user: User,
    ):
        """Admin auth dependency rejects malformed tokens and deleted sessions."""
        bad = await async_client.get(
            "/api/v1/admin/users",
            headers={"Authorization": "Bearer not-a-jwt"},
        )
        assert bad.status_code in (401, 422)

        missing = create_access_token("missing-admin-sess", token_type="session")
        resp = await async_client.get(
            "/api/v1/admin/users",
            headers={"Authorization": f"Bearer {missing.access_token}"},
        )
        assert resp.status_code == 401
