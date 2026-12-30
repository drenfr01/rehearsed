"""Integration tests for user-content CRUD, copy, and cross-tenant isolation."""

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent, AgentPersonality
from app.models.feedback import Feedback, FeedbackType
from app.models.scenario import Scenario
from app.models.simulation import SimulationSession
from tests.integration.test_api.helpers import (
    create_agent_voice,
    create_feedback,
    create_scenario,
    create_user_with_headers,
    unique_id,
)


@pytest.mark.integration
@pytest.mark.asyncio
class TestUserContentAuthAndVoices:
    """Verify authZ and voices listing for user content."""

    async def test_unauthenticated_rejected(self, async_client: AsyncClient):
        """Missing bearer token is rejected with 401."""
        resp = await async_client.get("/api/v1/user-content/scenarios")
        assert resp.status_code == 401

    async def test_malformed_token_and_unapproved_user_rejected(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Malformed tokens return 401 and unapproved users get 403."""
        bad = await async_client.get(
            "/api/v1/user-content/scenarios",
            headers={"Authorization": "Bearer not.a.jwt"},
        )
        assert bad.status_code == 401

        _, unapproved_headers = await create_user_with_headers(db_session, "unapp", is_approved=False)
        forbidden = await async_client.get("/api/v1/user-content/scenarios", headers=unapproved_headers)
        assert forbidden.status_code == 403

    async def test_get_agent_voices(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
    ):
        """Authenticated user can list available agent voices."""
        await create_agent_voice(db_session, "Zephyr")

        resp = await async_client.get("/api/v1/user-content/agent-voices", headers=authenticated_headers)
        assert resp.status_code == 200
        assert any(v["voice_name"] == "Zephyr" for v in resp.json())


@pytest.mark.integration
@pytest.mark.asyncio
class TestUserContentScenarios:
    """Test user-local scenarios CRUD, copy, and cross-tenant isolation."""

    async def test_create_update_delete_own_scenario(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Owner can create, update, and delete their own local scenario."""
        user_a, headers_a = await create_user_with_headers(db_session, "ua")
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

        update_resp = await async_client.put(
            f"/api/v1/user-content/scenarios/{sid}",
            headers=headers_a,
            json={"name": "My Updated Scenario"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "My Updated Scenario"

        assert (
            await async_client.delete(f"/api/v1/user-content/scenarios/{sid}", headers=headers_a)
        ).status_code == 200

    async def test_delete_scenario_cascades_child_agents_and_feedback(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Deleting a scenario removes its child agents and feedback instead of nulling FKs."""
        user_a, headers_a = await create_user_with_headers(db_session, "ua-cascade")
        scenario = await create_scenario(db_session, "Scenario With Children", owner_id=user_a.id)
        personality = AgentPersonality(
            name="Cascade Pers",
            personality_description="Desc",
            owner_id=user_a.id,
        )
        db_session.add(personality)
        await db_session.flush()
        agent_id = unique_id("cascade_agent")
        agent = Agent(
            id=agent_id,
            name="Child Student",
            scenario_id=scenario.id,
            agent_personality_id=personality.id,
            owner_id=user_a.id,
        )
        db_session.add(agent)
        feedback = await create_feedback(
            db_session,
            scenario.id,
            feedback_type=FeedbackType.INLINE,
            owner_id=user_a.id,
        )
        run_id = unique_id("cascade_run")
        run = SimulationSession(
            id=run_id,
            user_id=user_a.id,
            scenario_id=scenario.id,
            research_subject_id="subj_cascade",
            app_version="test",
            prompt_template_version="v1",
        )
        db_session.add(run)
        await db_session.commit()

        scenario_id = scenario.id
        feedback_id = feedback.id

        resp = await async_client.delete(
            f"/api/v1/user-content/scenarios/{scenario_id}",
            headers=headers_a,
        )
        assert resp.status_code == 200
        db_session.expire_all()
        assert await db_session.get(Scenario, scenario_id) is None
        assert await db_session.get(Agent, agent_id) is None
        assert await db_session.get(Feedback, feedback_id) is None
        detached_run = await db_session.get(SimulationSession, run_id)
        assert detached_run is not None
        assert detached_run.scenario_id is None

    async def test_cross_tenant_scenario_mutation_blocked(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Another user cannot update or delete a user's private scenario."""
        user_a, _ = await create_user_with_headers(db_session, "ua-iso")
        _, headers_b = await create_user_with_headers(db_session, "ub-iso")
        local_scenario = await create_scenario(db_session, "User A Scenario", owner_id=user_a.id)

        upd = await async_client.put(
            f"/api/v1/user-content/scenarios/{local_scenario.id}",
            headers=headers_b,
            json={"name": "Tampered"},
        )
        assert upd.status_code == 403

        delete = await async_client.delete(
            f"/api/v1/user-content/scenarios/{local_scenario.id}",
            headers=headers_b,
        )
        assert delete.status_code == 403

    async def test_copy_global_scenario_succeeds(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_scenario: Scenario,
    ):
        """POST /user-content/scenarios/{id}/copy should return 200 and copy teaching_objectives."""
        _, headers_a = await create_user_with_headers(db_session, "uacopy")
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
        owner, _ = await create_user_with_headers(db_session, "copyowner")
        _, intruder_headers = await create_user_with_headers(db_session, "copyintruder")
        private_s = await create_scenario(db_session, "Private Copy Target", owner_id=owner.id)

        resp = await async_client.post(
            f"/api/v1/user-content/scenarios/{private_s.id}/copy",
            headers=intruder_headers,
        )
        assert resp.status_code == 403

    async def test_list_my_scenarios_succeeds(self, async_client: AsyncClient, db_session: AsyncSession):
        """GET /user-content/scenarios should return 200."""
        _, headers_a = await create_user_with_headers(db_session, "ualist")
        resp = await async_client.get("/api/v1/user-content/scenarios", headers=headers_a)
        assert resp.status_code == 200

    async def test_create_scenario_response_includes_owner_id(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """POST /user-content/scenarios should return the caller's owner_id."""
        user_a, headers_a = await create_user_with_headers(db_session, "uaown")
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

    async def test_create_update_delete_own_personality(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Owner can create, update, and delete their own local personality."""
        user_a, headers_a = await create_user_with_headers(db_session, "pa")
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

        update_resp = await async_client.put(
            f"/api/v1/user-content/agent-personalities/{pid}",
            headers=headers_a,
            json={"name": "Bold Thinker"},
        )
        assert update_resp.status_code == 200
        assert update_resp.json()["name"] == "Bold Thinker"

        assert (
            await async_client.delete(f"/api/v1/user-content/agent-personalities/{pid}", headers=headers_a)
        ).status_code == 200

    async def test_copy_global_personality(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_agent_personality: AgentPersonality,
    ):
        """Authenticated user can copy a global agent personality."""
        _, headers_a = await create_user_with_headers(db_session, "pa-copy")
        copy_resp = await async_client.post(
            f"/api/v1/user-content/agent-personalities/{test_agent_personality.id}/copy",
            headers=headers_a,
        )
        assert copy_resp.status_code == 200

    async def test_copy_other_users_personality_forbidden(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Copying another user's private agent personality returns 403."""
        owner, _ = await create_user_with_headers(db_session, "pa-copy-owner")
        _, intruder_headers = await create_user_with_headers(db_session, "pa-copy-intruder")
        private_p = AgentPersonality(
            name="Private Personality Copy",
            personality_description="Only owner",
            owner_id=owner.id,
        )
        db_session.add(private_p)
        await db_session.commit()
        await db_session.refresh(private_p)

        resp = await async_client.post(
            f"/api/v1/user-content/agent-personalities/{private_p.id}/copy",
            headers=intruder_headers,
        )
        assert resp.status_code == 403

    async def test_cross_tenant_personality_mutation_blocked(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Another user cannot update or delete a user's private personality."""
        user_a, _ = await create_user_with_headers(db_session, "pa-iso")
        _, headers_b = await create_user_with_headers(db_session, "pb-iso")
        personality = AgentPersonality(
            name="Private Personality",
            personality_description="Owned by user A.",
            owner_id=user_a.id,
        )
        db_session.add(personality)
        await db_session.commit()
        await db_session.refresh(personality)

        upd = await async_client.put(
            f"/api/v1/user-content/agent-personalities/{personality.id}",
            headers=headers_b,
            json={"name": "Hack"},
        )
        assert upd.status_code == 403

        delete = await async_client.delete(
            f"/api/v1/user-content/agent-personalities/{personality.id}",
            headers=headers_b,
        )
        assert delete.status_code == 403

    async def test_list_my_personalities_succeeds(self, async_client: AsyncClient, db_session: AsyncSession):
        """GET /user-content/agent-personalities should return 200."""
        _, headers_a = await create_user_with_headers(db_session, "palist")
        resp = await async_client.get("/api/v1/user-content/agent-personalities", headers=headers_a)
        assert resp.status_code == 200

    async def test_create_personality_response_includes_owner_id(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """POST /user-content/agent-personalities should return the caller's owner_id."""
        user_a, headers_a = await create_user_with_headers(db_session, "paown")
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

    async def test_update_and_delete_own_agent(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_agent_personality: AgentPersonality,
    ):
        """Owner can update and delete their own local agent."""
        user_a, headers_a = await create_user_with_headers(db_session, "aa")
        local_scenario = await create_scenario(db_session, "Agent Scenario", owner_id=user_a.id)
        voice = await create_agent_voice(db_session, "Kore")
        local_agent = Agent(
            id=unique_id("ua"),
            name="Sam",
            scenario_id=local_scenario.id,
            agent_personality_id=test_agent_personality.id,
            voice_id=voice.id,
            display_text_color="mustard",
            owner_id=user_a.id,
        )
        db_session.add(local_agent)
        await db_session.commit()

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

    async def test_cross_tenant_agent_mutation_blocked(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_agent_personality: AgentPersonality,
    ):
        """Another user cannot update or delete a user's private agent."""
        user_a, _ = await create_user_with_headers(db_session, "aa-iso")
        _, headers_b = await create_user_with_headers(db_session, "ab-iso")
        local_scenario = await create_scenario(db_session, "Agent Iso Scenario", owner_id=user_a.id)
        local_agent = Agent(
            id=unique_id("ua-iso"),
            name="Sam",
            scenario_id=local_scenario.id,
            agent_personality_id=test_agent_personality.id,
            owner_id=user_a.id,
        )
        db_session.add(local_agent)
        await db_session.commit()

        upd = await async_client.put(
            f"/api/v1/user-content/agents/{local_agent.id}",
            headers=headers_b,
            json={"name": "Stolen"},
        )
        assert upd.status_code == 403

        delete = await async_client.delete(
            f"/api/v1/user-content/agents/{local_agent.id}",
            headers=headers_b,
        )
        assert delete.status_code == 403

    async def test_copy_global_agent_succeeds(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_agent: Agent,
    ):
        """POST /user-content/agents/{id}/copy should return 200."""
        user_a, headers_a = await create_user_with_headers(db_session, "aacopy")
        local_scenario = await create_scenario(db_session, "Copy Agent Scenario", owner_id=user_a.id)
        copy_agent = await async_client.post(
            f"/api/v1/user-content/agents/{test_agent.id}/copy",
            headers=headers_a,
            params={"target_scenario_id": local_scenario.id},
        )
        assert copy_agent.status_code == 200

    async def test_copy_other_users_agent_and_non_owned_target_forbidden(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_scenario: Scenario,
        test_agent: Agent,
        test_agent_personality: AgentPersonality,
    ):
        """Copying another user's private agent or targeting a global/other user's scenario returns 403."""
        owner, _ = await create_user_with_headers(db_session, "ag-copy-owner")
        intruder, intruder_headers = await create_user_with_headers(db_session, "ag-copy-intruder")
        owner_scenario = await create_scenario(db_session, "Owner Agent Scenario", owner_id=owner.id)
        intruder_scenario = await create_scenario(db_session, "Intruder Agent Scenario", owner_id=intruder.id)
        private_agent = Agent(
            id=unique_id("priv-copy-agent"),
            name="Private Student",
            scenario_id=owner_scenario.id,
            agent_personality_id=test_agent_personality.id,
            owner_id=owner.id,
        )
        db_session.add(private_agent)
        await db_session.commit()

        # Copying another user's private agent into intruder's own scenario -> 403
        priv_resp = await async_client.post(
            f"/api/v1/user-content/agents/{private_agent.id}/copy",
            headers=intruder_headers,
            params={"target_scenario_id": intruder_scenario.id},
        )
        assert priv_resp.status_code == 403

        # Copying a global agent into a global scenario -> 403
        global_target_resp = await async_client.post(
            f"/api/v1/user-content/agents/{test_agent.id}/copy",
            headers=intruder_headers,
            params={"target_scenario_id": test_scenario.id},
        )
        assert global_target_resp.status_code == 403

        # Copying a global agent into another user's private scenario -> 403
        other_target_resp = await async_client.post(
            f"/api/v1/user-content/agents/{test_agent.id}/copy",
            headers=intruder_headers,
            params={"target_scenario_id": owner_scenario.id},
        )
        assert other_target_resp.status_code == 403

    async def test_list_my_agents_succeeds(self, async_client: AsyncClient, db_session: AsyncSession):
        """GET /user-content/agents should return 200."""
        _, headers_a = await create_user_with_headers(db_session, "aalist")
        resp = await async_client.get("/api/v1/user-content/agents", headers=headers_a)
        assert resp.status_code == 200

    async def test_create_agent_with_voice_succeeds(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_agent_personality: AgentPersonality,
    ):
        """POST /user-content/agents with voice should return 200."""
        user_a, headers_a = await create_user_with_headers(db_session, "ac")
        local_scenario = await create_scenario(db_session, "Create Agent Scenario", owner_id=user_a.id)
        await create_agent_voice(db_session, "Aoede")

        resp = await async_client.post(
            "/api/v1/user-content/agents",
            headers=headers_a,
            json={
                "id": unique_id("uac"),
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
        user_a, headers_a = await create_user_with_headers(db_session, "aclr")
        local_scenario = await create_scenario(db_session, "Clear Color Scenario", owner_id=user_a.id)
        agent_id = unique_id("uac-clr")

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

    async def test_create_update_delete_own_feedback(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Owner can create, update, and delete their own local feedback."""
        user_a, headers_a = await create_user_with_headers(db_session, "fa")
        local_scenario = await create_scenario(db_session, "Feedback Scenario", owner_id=user_a.id)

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

        upd_fb = await async_client.put(
            f"/api/v1/user-content/feedback/{fb_id}",
            headers=headers_a,
            json={"objective": "Updated obj"},
        )
        assert upd_fb.status_code == 200
        assert upd_fb.json()["objective"] == "Updated obj"

        assert (
            await async_client.delete(f"/api/v1/user-content/feedback/{fb_id}", headers=headers_a)
        ).status_code == 200

    async def test_copy_global_feedback(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_scenario: Scenario,
    ):
        """Authenticated user can copy a global feedback configuration."""
        _, headers_a = await create_user_with_headers(db_session, "fa-copy")
        global_feedback = await create_feedback(db_session, test_scenario.id, owner_id=None)

        copy_fb = await async_client.post(
            f"/api/v1/user-content/feedback/{global_feedback.id}/copy",
            headers=headers_a,
        )
        assert copy_fb.status_code == 200

    async def test_copy_other_users_feedback_forbidden(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Copying another user's private feedback returns 403."""
        owner, _ = await create_user_with_headers(db_session, "fb-copy-owner")
        _, intruder_headers = await create_user_with_headers(db_session, "fb-copy-intruder")
        owner_scenario = await create_scenario(db_session, "Feedback Copy Owner Scenario", owner_id=owner.id)
        private_fb = await create_feedback(db_session, owner_scenario.id, owner_id=owner.id)

        resp = await async_client.post(
            f"/api/v1/user-content/feedback/{private_fb.id}/copy",
            headers=intruder_headers,
        )
        assert resp.status_code == 403

    async def test_cross_tenant_feedback_mutation_blocked(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Another user cannot update or delete a user's private feedback."""
        user_a, _ = await create_user_with_headers(db_session, "fa-iso")
        _, headers_b = await create_user_with_headers(db_session, "fb-iso")
        local_scenario = await create_scenario(db_session, "Feedback Iso Scenario", owner_id=user_a.id)
        local_feedback = await create_feedback(db_session, local_scenario.id, owner_id=user_a.id)

        upd = await async_client.put(
            f"/api/v1/user-content/feedback/{local_feedback.id}",
            headers=headers_b,
            json={"objective": "Tamper"},
        )
        assert upd.status_code == 403

        delete = await async_client.delete(
            f"/api/v1/user-content/feedback/{local_feedback.id}",
            headers=headers_b,
        )
        assert delete.status_code == 403

    async def test_list_my_feedback_succeeds(self, async_client: AsyncClient, db_session: AsyncSession):
        """GET /user-content/feedback should return 200."""
        _, headers_a = await create_user_with_headers(db_session, "falist")
        resp = await async_client.get("/api/v1/user-content/feedback", headers=headers_a)
        assert resp.status_code == 200

    async def test_feedback_rejects_inaccessible_or_missing_scenario(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Creating or updating feedback validates target scenario existence and ownership."""
        owner, _ = await create_user_with_headers(db_session, "fbowner")
        intruder, intruder_headers = await create_user_with_headers(db_session, "fbintruder")
        owner_scenario = await create_scenario(db_session, "Owner Private FB Scen", owner_id=owner.id)
        intruder_scenario = await create_scenario(db_session, "Intruder FB Scen", owner_id=intruder.id)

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
