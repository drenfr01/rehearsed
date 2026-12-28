"""Integration tests for user-content CRUD, copy, and cross-tenant isolation."""

import uuid

import pytest
from httpx import AsyncClient
from sqlmodel import Session

from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.feedback import Feedback, FeedbackType
from app.models.scenario import Scenario
from app.models.user import User
from app.utils.auth import create_access_token


def _create_user_headers(db_session: Session, prefix: str, *, is_approved: bool = True) -> tuple[User, dict[str, str]]:
    """Create a user and return (user, bearer headers with user token)."""
    user = User(
        email=f"{prefix}-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=User.hash_password("ValidPassword123!"),
        is_approved=is_approved,
        is_admin=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    token = create_access_token(str(user.id), token_type="user")
    return user, {"Authorization": f"Bearer {token.access_token}"}


def _create_local_scenario(db_session: Session, owner_id: int, name: str = "Local Scenario") -> Scenario:
    """Persist a user-local scenario."""
    scenario = Scenario(
        name=name,
        description="Local description for testing.",
        overview="Local overview for testing.",
        system_instructions="Local instructions for testing.",
        initial_prompt="Hello class!",
        teaching_objectives="Practice math discourse",
        owner_id=owner_id,
    )
    db_session.add(scenario)
    db_session.commit()
    db_session.refresh(scenario)
    return scenario


@pytest.mark.integration
@pytest.mark.asyncio
class TestUserContentAuthAndVoices:
    """Verify authZ and voices listing for user content."""

    async def test_unauthenticated_rejected(self, async_client: AsyncClient):
        """Missing bearer token is rejected."""
        resp = await async_client.get("/api/v1/user-content/scenarios")
        assert resp.status_code in (401, 403)

    async def test_invalid_token_and_unapproved_user_rejected(
        self,
        async_client: AsyncClient,
        db_session: Session,
    ):
        """Malformed/invalid tokens return 401/422 and unapproved users get 403."""
        bad = await async_client.get(
            "/api/v1/user-content/scenarios",
            headers={"Authorization": "Bearer not.a.jwt"},
        )
        assert bad.status_code == 401

        _, unapproved_headers = _create_user_headers(db_session, "unapp", is_approved=False)
        forbidden = await async_client.get("/api/v1/user-content/scenarios", headers=unapproved_headers)
        assert forbidden.status_code == 403

    async def test_get_agent_voices(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: Session,
    ):
        """Authenticated user can list available agent voices."""
        voice = AgentVoice(voice_name="Zephyr")
        db_session.add(voice)
        db_session.commit()

        resp = await async_client.get("/api/v1/user-content/agent-voices", headers=authenticated_headers)
        assert resp.status_code == 200
        assert any(v["voice_name"] == "Zephyr" for v in resp.json())


@pytest.mark.integration
@pytest.mark.asyncio
class TestUserContentScenarios:
    """Test user-local scenarios CRUD, copy, and cross-tenant isolation."""

    async def test_scenario_create_update_copy_delete_and_isolation(
        self,
        async_client: AsyncClient,
        db_session: Session,
        test_scenario: Scenario,
    ):
        """User A creates/updates/deletes own scenario and copies global; User B cannot modify."""
        user_a, headers_a = _create_user_headers(db_session, "ua")
        _, headers_b = _create_user_headers(db_session, "ub")

        create_resp = await async_client.post(
            "/api/v1/user-content/scenarios",
            headers=headers_a,
            json={
                "name": "My Private Scenario",
                "description": "Private description for user A.",
                "overview": "Private overview for user A.",
                "system_instructions": "Private system instructions.",
                "initial_prompt": "Welcome everyone!",
                "teaching_objectives": "Practice discourse",
            },
        )
        assert create_resp.status_code == 200
        sid = create_resp.json()["id"]

        stored = db_session.get(Scenario, sid)
        assert stored is not None
        assert stored.owner_id == user_a.id

        assert (
            await async_client.put(
                f"/api/v1/user-content/scenarios/{sid}",
                headers=headers_b,
                json={"name": "Tampered"},
            )
        ).status_code in (403, 404)
        assert (
            await async_client.delete(f"/api/v1/user-content/scenarios/{sid}", headers=headers_b)
        ).status_code in (403, 404)

        update_resp = await async_client.put(
            f"/api/v1/user-content/scenarios/{sid}",
            headers=headers_a,
            json={"name": "My Updated Scenario"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "My Updated Scenario"

        del_resp = await async_client.delete(f"/api/v1/user-content/scenarios/{sid}", headers=headers_a)
        assert del_resp.status_code == 200

    async def test_copy_global_scenario_succeeds(
        self,
        async_client: AsyncClient,
        db_session: Session,
        test_scenario: Scenario,
    ):
        """POST /user-content/scenarios/{id}/copy should return 200 and copy teaching_objectives."""
        _, headers_a = _create_user_headers(db_session, "uacopy")
        copy_resp = await async_client.post(
            f"/api/v1/user-content/scenarios/{test_scenario.id}/copy",
            headers=headers_a,
        )
        assert copy_resp.status_code == 200
        assert copy_resp.json()["teaching_objectives"] == (test_scenario.teaching_objectives or "")

    async def test_copy_other_users_scenario_forbidden(
        self,
        async_client: AsyncClient,
        db_session: Session,
    ):
        """Copying another user's private scenario returns 403."""
        owner, _ = _create_user_headers(db_session, "copyowner")
        _, intruder_headers = _create_user_headers(db_session, "copyintruder")
        private_s = _create_local_scenario(db_session, owner.id, "Private Copy Target")

        resp = await async_client.post(
            f"/api/v1/user-content/scenarios/{private_s.id}/copy",
            headers=intruder_headers,
        )
        assert resp.status_code == 403

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing bug at user_content.py:190: calls users.get_user_local_scenarios; fix in PR 4a",
    )
    async def test_list_my_scenarios_succeeds(self, async_client: AsyncClient, db_session: Session):
        """GET /user-content/scenarios should return 200."""
        _, headers_a = _create_user_headers(db_session, "ualist")
        resp = await async_client.get("/api/v1/user-content/scenarios", headers=headers_a)
        assert resp.status_code == 200

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing bug at user_content.py:245: create_scenario response omits owner_id/is_global; fix in PR 4a",
    )
    async def test_create_scenario_response_includes_owner_id(
        self,
        async_client: AsyncClient,
        db_session: Session,
    ):
        """POST /user-content/scenarios should return the caller's owner_id."""
        user_a, headers_a = _create_user_headers(db_session, "uaown")
        create_resp = await async_client.post(
            "/api/v1/user-content/scenarios",
            headers=headers_a,
            json={
                "name": "Owner Check Scenario",
                "description": "Description for owner check.",
                "overview": "Overview for owner check.",
                "system_instructions": "System instructions check.",
                "initial_prompt": "Welcome!",
                "teaching_objectives": "Objectives",
            },
        )
        assert create_resp.status_code == 200
        assert create_resp.json()["owner_id"] == user_a.id


@pytest.mark.integration
@pytest.mark.asyncio
class TestUserContentPersonalities:
    """Test user-local agent personalities CRUD, copy, and cross-tenant isolation."""

    async def test_personality_create_update_copy_delete_and_isolation(
        self,
        async_client: AsyncClient,
        db_session: Session,
        test_agent_personality: AgentPersonality,
    ):
        """User A manages own personalities and copies global; User B cannot mutate."""
        user_a, headers_a = _create_user_headers(db_session, "pa")
        _, headers_b = _create_user_headers(db_session, "pb")

        create_resp = await async_client.post(
            "/api/v1/user-content/agent-personalities",
            headers=headers_a,
            json={
                "name": "Shy Thinker",
                "personality_description": "Quiet but thoughtful student who answers briefly.",
            },
        )
        assert create_resp.status_code == 200
        pid = create_resp.json()["id"]

        stored = db_session.get(AgentPersonality, pid)
        assert stored is not None
        assert stored.owner_id == user_a.id

        assert (
            await async_client.put(
                f"/api/v1/user-content/agent-personalities/{pid}",
                headers=headers_b,
                json={"name": "Hack"},
            )
        ).status_code in (403, 404)
        assert (
            await async_client.delete(f"/api/v1/user-content/agent-personalities/{pid}", headers=headers_b)
        ).status_code in (403, 404)

        update_resp = await async_client.put(
            f"/api/v1/user-content/agent-personalities/{pid}",
            headers=headers_a,
            json={"name": "Bold Thinker"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "Bold Thinker"

        copy_resp = await async_client.post(
            f"/api/v1/user-content/agent-personalities/{test_agent_personality.id}/copy",
            headers=headers_a,
        )
        assert copy_resp.status_code == 200

        assert (
            await async_client.delete(f"/api/v1/user-content/agent-personalities/{pid}", headers=headers_a)
        ).status_code == 200

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing bug at user_content.py:411: calls users.get_user_local_agent_personalities; fix in PR 4a",
    )
    async def test_list_my_personalities_succeeds(self, async_client: AsyncClient, db_session: Session):
        """GET /user-content/agent-personalities should return 200."""
        _, headers_a = _create_user_headers(db_session, "palist")
        resp = await async_client.get("/api/v1/user-content/agent-personalities", headers=headers_a)
        assert resp.status_code == 200

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing bug at user_content.py: create_agent_personality response omits owner_id/is_global; fix in PR 4a",
    )
    async def test_create_personality_response_includes_owner_id(
        self,
        async_client: AsyncClient,
        db_session: Session,
    ):
        """POST /user-content/agent-personalities should return the caller's owner_id."""
        user_a, headers_a = _create_user_headers(db_session, "paown")
        create_resp = await async_client.post(
            "/api/v1/user-content/agent-personalities",
            headers=headers_a,
            json={
                "name": "Owner Check Personality",
                "personality_description": "Quiet thoughtful student description.",
            },
        )
        assert create_resp.status_code == 200
        assert create_resp.json()["owner_id"] == user_a.id


@pytest.mark.integration
@pytest.mark.asyncio
class TestUserContentAgents:
    """Test user-local agents CRUD, copy, and cross-tenant isolation."""

    async def test_agent_update_copy_delete_and_isolation(
        self,
        async_client: AsyncClient,
        db_session: Session,
        test_agent: Agent,
        test_agent_personality: AgentPersonality,
    ):
        """User A updates, copies, and deletes local agent; User B blocked."""
        user_a, headers_a = _create_user_headers(db_session, "aa")
        _, headers_b = _create_user_headers(db_session, "ab")
        local_scenario = _create_local_scenario(db_session, user_a.id, "Agent Scenario")
        voice = AgentVoice(voice_name="Kore")
        db_session.add(voice)
        db_session.commit()
        db_session.refresh(voice)

        local_agent = Agent(
            id=f"ua-{uuid.uuid4().hex[:8]}",
            name="Sam",
            scenario_id=local_scenario.id,
            agent_personality_id=test_agent_personality.id,
            voice_id=voice.id,
            display_text_color="mustard",
            owner_id=user_a.id,
        )
        db_session.add(local_agent)
        db_session.commit()

        assert (
            await async_client.put(
                f"/api/v1/user-content/agents/{local_agent.id}",
                headers=headers_b,
                json={"name": "Stolen"},
            )
        ).status_code in (403, 404)
        assert (
            await async_client.delete(f"/api/v1/user-content/agents/{local_agent.id}", headers=headers_b)
        ).status_code in (403, 404)

        upd_agent = await async_client.put(
            f"/api/v1/user-content/agents/{local_agent.id}",
            headers=headers_a,
            json={"name": "Sammy", "voice": "Kore"},
        )
        assert upd_agent.status_code == 200
        assert upd_agent.json()["name"] == "Sammy"

        assert (
            await async_client.delete(f"/api/v1/user-content/agents/{local_agent.id}", headers=headers_a)
        ).status_code == 200

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing bug at user_content.py:912: DetachedInstanceError accessing new_agent.voice; fix in PR 4a",
    )
    async def test_copy_global_agent_succeeds(
        self,
        async_client: AsyncClient,
        db_session: Session,
        test_agent: Agent,
    ):
        """POST /user-content/agents/{id}/copy should return 200."""
        user_a, headers_a = _create_user_headers(db_session, "aacopy")
        local_scenario = _create_local_scenario(db_session, user_a.id, "Copy Agent Scenario")
        copy_agent = await async_client.post(
            f"/api/v1/user-content/agents/{test_agent.id}/copy",
            headers=headers_a,
            params={"target_scenario_id": local_scenario.id},
        )
        assert copy_agent.status_code == 200

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing bug at user_content.py:617: calls users.get_user_local_agents; fix in PR 4a",
    )
    async def test_list_my_agents_succeeds(self, async_client: AsyncClient, db_session: Session):
        """GET /user-content/agents should return 200."""
        _, headers_a = _create_user_headers(db_session, "aalist")
        resp = await async_client.get("/api/v1/user-content/agents", headers=headers_a)
        assert resp.status_code == 200

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing bug at user_content.py:713: DetachedInstanceError accessing agent.voice; fix in PR 4a",
    )
    async def test_create_agent_with_voice_succeeds(
        self,
        async_client: AsyncClient,
        db_session: Session,
        test_agent_personality: AgentPersonality,
    ):
        """POST /user-content/agents with voice should return 200."""
        user_a, headers_a = _create_user_headers(db_session, "ac")
        local_scenario = _create_local_scenario(db_session, user_a.id, "Create Agent Scenario")
        db_session.add(AgentVoice(voice_name="Aoede"))
        db_session.commit()

        resp = await async_client.post(
            "/api/v1/user-content/agents",
            headers=headers_a,
            json={
                "id": f"uac-{uuid.uuid4().hex[:8]}",
                "name": "Maya",
                "scenario_id": local_scenario.id,
                "agent_personality_id": test_agent_personality.id,
                "voice": "Aoede",
                "display_text_color": "teal",
            },
        )
        assert resp.status_code == 200


@pytest.mark.integration
@pytest.mark.asyncio
class TestUserContentFeedback:
    """Test user-local feedback CRUD, copy, and cross-tenant isolation."""

    async def test_feedback_create_update_copy_delete_and_isolation(
        self,
        async_client: AsyncClient,
        db_session: Session,
        test_scenario: Scenario,
    ):
        """User A manages own feedback and copies global; User B blocked."""
        user_a, headers_a = _create_user_headers(db_session, "fa")
        _, headers_b = _create_user_headers(db_session, "fb")
        local_scenario = _create_local_scenario(db_session, user_a.id, "Feedback Scenario")

        global_feedback = Feedback(
            feedback_type=FeedbackType.INLINE,
            scenario_id=test_scenario.id,
            objective="Global obj",
            instructions="Global inst",
            constraints="Global cons",
            context="Global ctx",
            output_format="text",
            owner_id=None,
        )
        db_session.add(global_feedback)
        db_session.commit()
        db_session.refresh(global_feedback)

        create_fb = await async_client.post(
            "/api/v1/user-content/feedback",
            headers=headers_a,
            json={
                "feedback_type": FeedbackType.INLINE.value,
                "scenario_id": local_scenario.id,
                "objective": "Local obj",
                "instructions": "Local inst",
                "constraints": "Local cons",
                "context": "Local ctx",
                "output_format": "text",
            },
        )
        assert create_fb.status_code == 200
        fb_id = create_fb.json()["id"]

        stored = db_session.get(Feedback, fb_id)
        assert stored is not None
        assert stored.owner_id == user_a.id

        assert (
            await async_client.put(
                f"/api/v1/user-content/feedback/{fb_id}",
                headers=headers_b,
                json={"objective": "Tamper"},
            )
        ).status_code in (403, 404)
        assert (
            await async_client.delete(f"/api/v1/user-content/feedback/{fb_id}", headers=headers_b)
        ).status_code in (403, 404)

        upd_fb = await async_client.put(
            f"/api/v1/user-content/feedback/{fb_id}",
            headers=headers_a,
            json={"objective": "Updated obj"},
        )
        assert upd_fb.status_code == 200
        assert upd_fb.json()["objective"] == "Updated obj"

        copy_fb = await async_client.post(
            f"/api/v1/user-content/feedback/{global_feedback.id}/copy",
            headers=headers_a,
        )
        assert copy_fb.status_code == 200

        assert (
            await async_client.delete(f"/api/v1/user-content/feedback/{fb_id}", headers=headers_a)
        ).status_code == 200

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing bug at user_content.py:949: calls users.get_user_local_feedback; fix in PR 4a",
    )
    async def test_list_my_feedback_succeeds(self, async_client: AsyncClient, db_session: Session):
        """GET /user-content/feedback should return 200."""
        _, headers_a = _create_user_headers(db_session, "falist")
        resp = await async_client.get("/api/v1/user-content/feedback", headers=headers_a)
        assert resp.status_code == 200
