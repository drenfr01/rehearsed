"""Integration tests for user-content CRUD, copy, and cross-tenant isolation."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.feedback import Feedback, FeedbackType
from app.models.scenario import Scenario
from app.models.user import User
from app.utils.auth import create_access_token


async def _create_user_headers(
    db_session: AsyncSession,
    prefix: str,
    *,
    is_approved: bool = True,
) -> tuple[User, dict[str, str]]:
    """Create a user and return (user, bearer headers with user token)."""
    user = User(
        email=f"{prefix}-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=User.hash_password("ValidPassword123!"),
        is_approved=is_approved,
        is_admin=False,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    token = create_access_token(str(user.id), token_type="user")
    return user, {"Authorization": f"Bearer {token.access_token}"}


async def _create_local_scenario(db_session: AsyncSession, owner_id: int, name: str = "Local Scenario") -> Scenario:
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
    await db_session.commit()
    await db_session.refresh(scenario)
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
        db_session: AsyncSession,
    ):
        """Malformed/invalid tokens return 401/422 and unapproved users get 403."""
        bad = await async_client.get(
            "/api/v1/user-content/scenarios",
            headers={"Authorization": "Bearer not.a.jwt"},
        )
        assert bad.status_code == 401

        _, unapproved_headers = await _create_user_headers(db_session, "unapp", is_approved=False)
        forbidden = await async_client.get("/api/v1/user-content/scenarios", headers=unapproved_headers)
        assert forbidden.status_code == 403

    async def test_get_agent_voices(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
    ):
        """Authenticated user can list available agent voices."""
        voice = AgentVoice(voice_name="Zephyr")
        db_session.add(voice)
        await db_session.commit()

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
        db_session: AsyncSession,
        test_scenario: Scenario,
    ):
        """User A creates/updates/deletes own scenario and copies global; User B cannot modify."""
        user_a, headers_a = await _create_user_headers(db_session, "ua")
        _, headers_b = await _create_user_headers(db_session, "ub")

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

        stored = await db_session.get(Scenario, sid)
        assert stored is not None
        assert stored.owner_id == user_a.id

        assert (
            await async_client.put(
                f"/api/v1/user-content/scenarios/{sid}",
                headers=headers_b,
                json={"name": "Tampered"},
            )
        ).status_code in (403, 404)
        assert (await async_client.delete(f"/api/v1/user-content/scenarios/{sid}", headers=headers_b)).status_code in (
            403,
            404,
        )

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
        db_session: AsyncSession,
        test_scenario: Scenario,
    ):
        """POST /user-content/scenarios/{id}/copy should return 200 and copy teaching_objectives."""
        _, headers_a = await _create_user_headers(db_session, "uacopy")
        copy_resp = await async_client.post(
            f"/api/v1/user-content/scenarios/{test_scenario.id}/copy",
            headers=headers_a,
        )
        assert copy_resp.status_code == 200
        assert copy_resp.json()["teaching_objectives"] == (test_scenario.teaching_objectives or "")

    async def test_copy_other_users_scenario_forbidden(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Copying another user's private scenario returns 403."""
        owner, _ = await _create_user_headers(db_session, "copyowner")
        _, intruder_headers = await _create_user_headers(db_session, "copyintruder")
        private_s = await _create_local_scenario(db_session, owner.id, "Private Copy Target")

        resp = await async_client.post(
            f"/api/v1/user-content/scenarios/{private_s.id}/copy",
            headers=intruder_headers,
        )
        assert resp.status_code == 403

    async def test_list_my_scenarios_succeeds(self, async_client: AsyncClient, db_session: AsyncSession):
        """GET /user-content/scenarios should return 200."""
        _, headers_a = await _create_user_headers(db_session, "ualist")
        resp = await async_client.get("/api/v1/user-content/scenarios", headers=headers_a)
        assert resp.status_code == 200

    async def test_create_scenario_response_includes_owner_id(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """POST /user-content/scenarios should return the caller's owner_id."""
        user_a, headers_a = await _create_user_headers(db_session, "uaown")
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
        db_session: AsyncSession,
        test_agent_personality: AgentPersonality,
    ):
        """User A manages own personalities and copies global; User B cannot mutate."""
        user_a, headers_a = await _create_user_headers(db_session, "pa")
        _, headers_b = await _create_user_headers(db_session, "pb")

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

        stored = await db_session.get(AgentPersonality, pid)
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

    async def test_list_my_personalities_succeeds(self, async_client: AsyncClient, db_session: AsyncSession):
        """GET /user-content/agent-personalities should return 200."""
        _, headers_a = await _create_user_headers(db_session, "palist")
        resp = await async_client.get("/api/v1/user-content/agent-personalities", headers=headers_a)
        assert resp.status_code == 200

    async def test_create_personality_response_includes_owner_id(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """POST /user-content/agent-personalities should return the caller's owner_id."""
        user_a, headers_a = await _create_user_headers(db_session, "paown")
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
        db_session: AsyncSession,
        test_agent: Agent,
        test_agent_personality: AgentPersonality,
    ):
        """User A updates, copies, and deletes local agent; User B blocked."""
        user_a, headers_a = await _create_user_headers(db_session, "aa")
        _, headers_b = await _create_user_headers(db_session, "ab")
        local_scenario = await _create_local_scenario(db_session, user_a.id, "Agent Scenario")
        voice = AgentVoice(voice_name="Kore")
        db_session.add(voice)
        await db_session.commit()
        await db_session.refresh(voice)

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
        await db_session.commit()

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

    async def test_copy_global_agent_succeeds(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_agent: Agent,
    ):
        """POST /user-content/agents/{id}/copy should return 200."""
        user_a, headers_a = await _create_user_headers(db_session, "aacopy")
        local_scenario = await _create_local_scenario(db_session, user_a.id, "Copy Agent Scenario")
        copy_agent = await async_client.post(
            f"/api/v1/user-content/agents/{test_agent.id}/copy",
            headers=headers_a,
            params={"target_scenario_id": local_scenario.id},
        )
        assert copy_agent.status_code == 200

    async def test_list_my_agents_succeeds(self, async_client: AsyncClient, db_session: AsyncSession):
        """GET /user-content/agents should return 200."""
        _, headers_a = await _create_user_headers(db_session, "aalist")
        resp = await async_client.get("/api/v1/user-content/agents", headers=headers_a)
        assert resp.status_code == 200

    async def test_create_agent_with_voice_succeeds(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_agent_personality: AgentPersonality,
    ):
        """POST /user-content/agents with voice should return 200."""
        user_a, headers_a = await _create_user_headers(db_session, "ac")
        local_scenario = await _create_local_scenario(db_session, user_a.id, "Create Agent Scenario")
        db_session.add(AgentVoice(voice_name="Aoede"))
        await db_session.commit()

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

    async def test_update_agent_empty_string_clears_display_text_color(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_agent_personality: AgentPersonality,
    ):
        """PUT /user-content/agents/{id} with display_text_color='' clears the field."""
        user_a, headers_a = await _create_user_headers(db_session, "aclr")
        local_scenario = await _create_local_scenario(db_session, user_a.id, "Clear Color Scenario")
        agent_id = f"uac-clr-{uuid.uuid4().hex[:8]}"

        created = await async_client.post(
            "/api/v1/user-content/agents",
            headers=headers_a,
            json={
                "id": agent_id,
                "name": "Maya",
                "scenario_id": local_scenario.id,
                "agent_personality_id": test_agent_personality.id,
                "display_text_color": "teal",
            },
        )
        assert created.status_code == 200
        assert created.json()["display_text_color"] == "teal"

        updated = await async_client.put(
            f"/api/v1/user-content/agents/{agent_id}",
            headers=headers_a,
            json={"display_text_color": ""},
        )
        assert updated.status_code == 200
        assert updated.json()["display_text_color"] == ""


@pytest.mark.integration
@pytest.mark.asyncio
class TestUserContentFeedback:
    """Test user-local feedback CRUD, copy, and cross-tenant isolation."""

    async def test_feedback_create_update_copy_delete_and_isolation(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_scenario: Scenario,
    ):
        """User A manages own feedback and copies global; User B blocked."""
        user_a, headers_a = await _create_user_headers(db_session, "fa")
        _, headers_b = await _create_user_headers(db_session, "fb")
        local_scenario = await _create_local_scenario(db_session, user_a.id, "Feedback Scenario")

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
        await db_session.commit()
        await db_session.refresh(global_feedback)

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

        stored = await db_session.get(Feedback, fb_id)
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

    async def test_list_my_feedback_succeeds(self, async_client: AsyncClient, db_session: AsyncSession):
        """GET /user-content/feedback should return 200."""
        _, headers_a = await _create_user_headers(db_session, "falist")
        resp = await async_client.get("/api/v1/user-content/feedback", headers=headers_a)
        assert resp.status_code == 200

    async def test_feedback_rejects_inaccessible_or_missing_scenario(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Creating or updating feedback validates target scenario existence and ownership."""
        owner, _ = await _create_user_headers(db_session, "fbowner")
        intruder, intruder_headers = await _create_user_headers(db_session, "fbintruder")
        owner_scenario = await _create_local_scenario(db_session, owner.id, "Owner Private FB Scen")
        intruder_scenario = await _create_local_scenario(db_session, intruder.id, "Intruder FB Scen")

        base_payload = {
            "feedback_type": FeedbackType.INLINE.value,
            "objective": "Obj",
            "instructions": "Inst",
            "constraints": "Cons",
            "context": "Ctx",
            "output_format": "text",
        }

        create_forbidden = await async_client.post(
            "/api/v1/user-content/feedback",
            headers=intruder_headers,
            json={**base_payload, "scenario_id": owner_scenario.id},
        )
        assert create_forbidden.status_code == 403

        create_missing = await async_client.post(
            "/api/v1/user-content/feedback",
            headers=intruder_headers,
            json={**base_payload, "scenario_id": 999999},
        )
        assert create_missing.status_code == 404

        created = await async_client.post(
            "/api/v1/user-content/feedback",
            headers=intruder_headers,
            json={**base_payload, "scenario_id": intruder_scenario.id},
        )
        assert created.status_code == 200
        fb_id = created.json()["id"]

        update_forbidden = await async_client.put(
            f"/api/v1/user-content/feedback/{fb_id}",
            headers=intruder_headers,
            json={"scenario_id": owner_scenario.id},
        )
        assert update_forbidden.status_code == 403

        update_missing = await async_client.put(
            f"/api/v1/user-content/feedback/{fb_id}",
            headers=intruder_headers,
            json={"scenario_id": 999999},
        )
        assert update_missing.status_code == 404

    async def test_copy_other_users_private_content_forbidden(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """User B receives 403 when copying User A's private personality, agent, or feedback."""
        owner, _ = await _create_user_headers(db_session, "privowner")
        intruder, intruder_headers = await _create_user_headers(db_session, "privintruder")
        owner_scenario = await _create_local_scenario(db_session, owner.id, "Owner Private Copy Scen")
        intruder_scenario = await _create_local_scenario(db_session, intruder.id, "Intruder Target Scen")

        private_personality = AgentPersonality(
            name="Owner Private Personality",
            personality_description="Private personality description.",
            owner_id=owner.id,
        )
        db_session.add(private_personality)
        await db_session.commit()
        await db_session.refresh(private_personality)

        private_agent = Agent(
            id=f"priv-agent-{uuid.uuid4().hex[:8]}",
            name="Private Agent",
            scenario_id=owner_scenario.id,
            agent_personality_id=private_personality.id,
            owner_id=owner.id,
        )
        private_feedback = Feedback(
            feedback_type=FeedbackType.INLINE,
            scenario_id=owner_scenario.id,
            objective="Private obj",
            instructions="Private inst",
            constraints="Private cons",
            context="Private ctx",
            output_format="text",
            owner_id=owner.id,
        )
        db_session.add_all([private_agent, private_feedback])
        await db_session.commit()
        await db_session.refresh(private_feedback)

        p_resp = await async_client.post(
            f"/api/v1/user-content/agent-personalities/{private_personality.id}/copy",
            headers=intruder_headers,
        )
        assert p_resp.status_code == 403

        a_resp = await async_client.post(
            f"/api/v1/user-content/agents/{private_agent.id}/copy",
            headers=intruder_headers,
            params={"target_scenario_id": intruder_scenario.id},
        )
        assert a_resp.status_code == 403

        f_resp = await async_client.post(
            f"/api/v1/user-content/feedback/{private_feedback.id}/copy",
            headers=intruder_headers,
        )
        assert f_resp.status_code == 403
