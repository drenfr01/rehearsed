"""Integration tests for scenario API endpoints."""

import asyncio
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.scenario import Scenario
from app.models.user import User
from app.utils.auth import create_access_token


async def _create_user_with_token(db_session: AsyncSession, prefix: str = "scenuser") -> tuple[User, dict[str, str]]:
    """Persist an approved user and return (user, user-token auth headers)."""
    user = User(
        email=f"{prefix}-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=User.hash_password("ValidPassword123!"),
        is_approved=True,
        is_admin=False,
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    token = create_access_token(str(user.id), token_type="user")
    return user, {"Authorization": f"Bearer {token.access_token}"}


async def _create_scenario(db_session: AsyncSession, name: str, owner_id: int | None = None) -> Scenario:
    """Persist a global or user-local scenario."""
    scenario = Scenario(
        name=name,
        description=f"Description for {name}",
        overview=f"Overview for {name}",
        system_instructions=f"Instructions for {name}",
        initial_prompt="Hello class!",
        teaching_objectives="Teach fractions",
        owner_id=owner_id,
    )
    db_session.add(scenario)
    await db_session.commit()
    await db_session.refresh(scenario)
    return scenario


@pytest.mark.integration
@pytest.mark.asyncio
class TestGetAllScenarios:
    """Test GET /api/v1/scenario/get-all."""

    async def test_unauthenticated_returns_global_only(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
    ):
        """Unauthenticated callers see global scenarios without other users' private scenarios."""
        global_s = await _create_scenario(db_session, "Global Math", owner_id=None)
        private_s = await _create_scenario(db_session, "Private Math", owner_id=test_user.id)

        response = await async_client.get("/api/v1/scenario/get-all")

        assert response.status_code == 200
        ids = {s["id"] for s in response.json()}
        assert global_s.id in ids
        assert private_s.id not in ids

    async def test_session_token_returns_global_and_own_local(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        db_session: AsyncSession,
        test_user: User,
    ):
        """Authenticated session token receives global + own scenarios, excluding other users'."""
        other_user, _ = await _create_user_with_token(db_session, "other")
        global_s = await _create_scenario(db_session, "Global Scenario", owner_id=None)
        own_s = await _create_scenario(db_session, "Own Scenario", owner_id=test_user.id)
        other_s = await _create_scenario(db_session, "Other Scenario", owner_id=other_user.id)

        response = await async_client.get("/api/v1/scenario/get-all", headers=authenticated_headers)

        assert response.status_code == 200
        ids = {s["id"] for s in response.json()}
        assert global_s.id in ids
        assert own_s.id in ids
        assert other_s.id not in ids

    async def test_user_token_works(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """User token works identically to session token on get-all."""
        user, headers = await _create_user_with_token(db_session, "utok")
        own_s = await _create_scenario(db_session, "User Token Scenario", owner_id=user.id)

        response = await async_client.get("/api/v1/scenario/get-all", headers=headers)

        assert response.status_code == 200
        ids = {s["id"] for s in response.json()}
        assert own_s.id in ids

    async def test_unauthenticated_returns_200_with_global_scenarios(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Baseline: unauthenticated get-all returns 200 including global scenarios."""
        global_s = await _create_scenario(db_session, "Baseline Global", owner_id=None)

        response = await async_client.get("/api/v1/scenario/get-all")

        assert response.status_code == 200
        assert any(s["id"] == global_s.id for s in response.json())

    async def test_invalid_bearer_falls_back_to_global(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
    ):
        """Malformed/invalid bearer tokens fall back to unauthenticated global view."""
        global_s = await _create_scenario(db_session, "Global Fallback", owner_id=None)
        private_s = await _create_scenario(db_session, "Private Hidden", owner_id=test_user.id)

        response = await async_client.get(
            "/api/v1/scenario/get-all",
            headers={"Authorization": "Bearer not-a-valid-token"},
        )

        assert response.status_code == 200
        ids = {s["id"] for s in response.json()}
        assert global_s.id in ids
        assert private_s.id not in ids

    async def test_concurrent_get_all_requests_succeed(
        self,
        sync_db_session,
    ):
        """Concurrent requests complete cleanly over async SQLAlchemy pool connections."""
        from httpx import ASGITransport

        from app.main import app

        global_s = Scenario(
            name="Concurrent Global",
            description="Description for Concurrent Global",
            overview="Overview for Concurrent Global",
            system_instructions="Instructions for Concurrent Global",
            initial_prompt="Hello class!",
            teaching_objectives="Teach fractions",
            owner_id=None,
        )
        sync_db_session.add(global_s)
        sync_db_session.commit()
        sync_db_session.refresh(global_s)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            responses = await asyncio.gather(*(client.get("/api/v1/scenario/get-all") for _ in range(5)))

        assert all(r.status_code == 200 for r in responses)
        assert all(any(s["id"] == global_s.id for s in r.json()) for r in responses)


@pytest.mark.integration
@pytest.mark.asyncio
class TestScenarioByIdAndSelection:
    """Test get-by-id and set-current-by-id endpoints."""

    async def test_get_scenario_by_id(
        self,
        async_client: AsyncClient,
        test_scenario: Scenario,
    ):
        """GET /get-by-id/{id} returns scenario payload."""
        response = await async_client.get(f"/api/v1/scenario/get-by-id/{test_scenario.id}")

        assert response.status_code == 200
        assert response.json()["id"] == test_scenario.id
        assert response.json()["name"] == test_scenario.name

    async def test_set_current_scenario_by_id(
        self,
        async_client: AsyncClient,
        authenticated_headers: dict,
        test_scenario: Scenario,
    ):
        """POST /set-current-by-id sets and returns the scenario for authenticated callers."""
        response = await async_client.post(
            "/api/v1/scenario/set-current-by-id",
            headers=authenticated_headers,
            json={"scenario_id": test_scenario.id},
        )

        assert response.status_code == 200
        assert response.json()["id"] == test_scenario.id

    async def test_get_by_id_enforces_ownership(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
    ):
        """Private scenarios are visible only to owner; missing ID returns 404."""
        owner, owner_headers = await _create_user_with_token(db_session, "getowner")
        _, other_headers = await _create_user_with_token(db_session, "getother")
        local_s = await _create_scenario(db_session, "Owner Private Get", owner_id=owner.id)

        assert (
            await async_client.get(f"/api/v1/scenario/get-by-id/{local_s.id}", headers=owner_headers)
        ).status_code == 200
        assert (
            await async_client.get(f"/api/v1/scenario/get-by-id/{local_s.id}", headers=other_headers)
        ).status_code == 403
        assert (await async_client.get(f"/api/v1/scenario/get-by-id/{local_s.id}")).status_code == 403
        assert (await async_client.get("/api/v1/scenario/get-by-id/999999")).status_code == 404

    async def test_set_current_scenario_requires_auth_and_ownership(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_scenario: Scenario,
    ):
        """POST /set-current-by-id requires auth (401) and enforces ownership (403/404)."""
        owner, owner_headers = await _create_user_with_token(db_session, "setowner")
        _, other_headers = await _create_user_with_token(db_session, "setother")
        local_s = await _create_scenario(db_session, "Owner Private Set", owner_id=owner.id)

        anon = await async_client.post(
            "/api/v1/scenario/set-current-by-id",
            json={"scenario_id": test_scenario.id},
        )
        assert anon.status_code == 401

        other = await async_client.post(
            "/api/v1/scenario/set-current-by-id",
            headers=other_headers,
            json={"scenario_id": local_s.id},
        )
        assert other.status_code == 403

        own = await async_client.post(
            "/api/v1/scenario/set-current-by-id",
            headers=owner_headers,
            json={"scenario_id": local_s.id},
        )
        assert own.status_code == 200
        assert own.json()["id"] == local_s.id

        missing = await async_client.post(
            "/api/v1/scenario/set-current-by-id",
            headers=owner_headers,
            json={"scenario_id": 999999},
        )
        assert missing.status_code == 404


@pytest.mark.integration
@pytest.mark.asyncio
class TestGetScenarioAgents:
    """Test GET /api/v1/scenario/{scenario_id}/agents."""

    async def test_global_scenario_agents_accessible(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_scenario: Scenario,
        test_agent_personality: AgentPersonality,
    ):
        """Global scenario agents are readable unauthenticated with voice and personality."""
        voice = AgentVoice(voice_name="Aoede")
        db_session.add(voice)
        await db_session.commit()
        await db_session.refresh(voice)

        agent = Agent(
            id=f"agent-{uuid.uuid4().hex[:8]}",
            name="Maya",
            scenario_id=test_scenario.id,
            agent_personality_id=test_agent_personality.id,
            voice_id=voice.id,
            display_text_color="teal",
            objective="Learn math",
            instructions="Ask questions",
            constraints="Stay in character",
            context="8th grade",
        )
        db_session.add(agent)
        await db_session.commit()

        response = await async_client.get(f"/api/v1/scenario/{test_scenario.id}/agents")

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["name"] == "Maya"
        assert data[0]["voice"] == "Aoede"
        assert data[0]["agent_personality"]["id"] == test_agent_personality.id

    async def test_local_scenario_agents_owner_only(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_agent_personality: AgentPersonality,
    ):
        """Owner can read local scenario agents; other users and unauthenticated get 403."""
        owner, owner_headers = await _create_user_with_token(db_session, "owner")
        _, other_headers = await _create_user_with_token(db_session, "stranger")
        local_s = await _create_scenario(db_session, "Owner Local", owner_id=owner.id)
        agent = Agent(
            id=f"local-agent-{uuid.uuid4().hex[:8]}",
            name="Leo",
            scenario_id=local_s.id,
            agent_personality_id=test_agent_personality.id,
            owner_id=owner.id,
        )
        db_session.add(agent)
        await db_session.commit()

        ok_resp = await async_client.get(f"/api/v1/scenario/{local_s.id}/agents", headers=owner_headers)
        assert ok_resp.status_code == 200
        assert len(ok_resp.json()) == 1

        other_resp = await async_client.get(f"/api/v1/scenario/{local_s.id}/agents", headers=other_headers)
        assert other_resp.status_code == 403

        anon_resp = await async_client.get(f"/api/v1/scenario/{local_s.id}/agents")
        assert anon_resp.status_code == 403

    async def test_nonexistent_scenario_returns_404(self, async_client: AsyncClient):
        """Unknown scenario ID returns 404."""
        response = await async_client.get("/api/v1/scenario/999999/agents")
        assert response.status_code == 404
