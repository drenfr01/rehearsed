"""Integration tests for LLM models and agent LLM config API endpoints."""

import pytest
from sqlalchemy import asc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.models.agent_llm_config import AgentLlmConfig, AgentType, ThinkingLevel
from app.models.llm_model import LlmModel


@pytest.fixture
async def seed_llm_models(db_session: AsyncSession):
    """Seed active Gemini Helium/Neon/Decision/Live models for testing (idempotent)."""
    for name in ["gemini-helium", "gemini-4-neon", "gemini-decision-2", "gemini-live-1"]:
        result = await db_session.execute(select(LlmModel).where(col(LlmModel.name) == name))
        existing = result.scalars().first()
        if not existing:
            db_session.add(LlmModel(name=name))
    await db_session.commit()

    result = await db_session.execute(select(LlmModel).order_by(asc(col(LlmModel.name))))
    return list(result.scalars().all())


@pytest.fixture
async def seed_llm_configs(db_session: AsyncSession, seed_llm_models):
    """Seed default agent-LLM configs with latency-first thinking levels."""
    models_by_name = {m.name: m for m in seed_llm_models}
    helium_id = models_by_name["gemini-helium"].id
    live_id = models_by_name["gemini-live-1"].id
    mappings = [
        (AgentType.STUDENT_AGENT, helium_id, ThinkingLevel.LOW),
        (AgentType.STUDENT_CHOICE_AGENT, helium_id, ThinkingLevel.MINIMAL),
        (AgentType.VOICE_INGRESS, helium_id, ThinkingLevel.MINIMAL),
        (AgentType.INLINE_FEEDBACK, helium_id, ThinkingLevel.LOW),
        (AgentType.SUMMARY_FEEDBACK, helium_id, ThinkingLevel.MEDIUM),
        (AgentType.GEMINI_LIVE, live_id, ThinkingLevel.MINIMAL),
    ]
    for agent_type, model_id, thinking_level in mappings:
        result = await db_session.execute(select(AgentLlmConfig).where(col(AgentLlmConfig.agent_type) == agent_type))
        existing = result.scalars().first()
        if not existing:
            db_session.add(
                AgentLlmConfig(
                    agent_type=agent_type,
                    llm_model_id=model_id,
                    thinking_level=thinking_level,
                )
            )
    await db_session.commit()
    result = await db_session.execute(select(AgentLlmConfig))
    return list(result.scalars().all())


@pytest.mark.integration
@pytest.mark.asyncio
class TestGetLlmModels:
    """Test GET /api/v1/llm-models."""

    async def test_unauthenticated_returns_401(self, async_client):
        response = await async_client.get("/api/v1/llm-models")
        assert response.status_code == 401

    async def test_returns_models_with_allowed_thinking_levels(self, async_client, admin_headers, seed_llm_models):
        response = await async_client.get("/api/v1/llm-models", headers=admin_headers)
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 4
        by_name = {m["name"]: m for m in data}
        assert by_name["gemini-helium"]["allowed_thinking_levels"] == ["minimal", "low", "medium", "high"]
        assert by_name["gemini-4-neon"]["allowed_thinking_levels"] == ["low", "medium", "high", "xhigh"]
        assert by_name["gemini-decision-2"]["allowed_thinking_levels"] == ["minimal"]
        assert by_name["gemini-live-1"]["allowed_thinking_levels"] == ["minimal", "low", "medium", "high"]
        assert by_name["gemini-live-1"]["allowed_agent_types"] == ["gemini_live"]
        assert by_name["gemini-decision-2"]["allowed_agent_types"] == ["student_choice_agent"]
        assert "gemini_live" not in by_name["gemini-helium"]["allowed_agent_types"]


@pytest.mark.integration
@pytest.mark.asyncio
class TestGetAgentLlmConfigs:
    """Test GET /api/v1/llm-config."""

    async def test_unauthenticated_returns_401(self, async_client):
        response = await async_client.get("/api/v1/llm-config")
        assert response.status_code == 401

    async def test_returns_all_six_configs_with_thinking_levels(self, async_client, admin_headers, seed_llm_configs):
        response = await async_client.get("/api/v1/llm-config", headers=admin_headers)
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 6
        by_type = {c["agent_type"]: c for c in data}
        assert set(by_type.keys()) == {
            "student_agent",
            "student_choice_agent",
            "voice_ingress",
            "inline_feedback",
            "summary_feedback",
            "gemini_live",
        }
        assert by_type["voice_ingress"]["thinking_level"] == "minimal"
        assert by_type["summary_feedback"]["thinking_level"] == "medium"
        assert by_type["gemini_live"]["llm_model_name"] == "gemini-live-1"
        assert by_type["gemini_live"]["thinking_level"] == "minimal"


@pytest.mark.integration
@pytest.mark.asyncio
class TestUpdateAgentLlmConfig:
    """Test POST /api/v1/llm-config."""

    async def test_unauthenticated_returns_401(self, async_client):
        response = await async_client.post(
            "/api/v1/llm-config",
            json={
                "agent_type": "student_agent",
                "llm_model_id": 1,
                "thinking_level": "low",
            },
        )
        assert response.status_code == 401

    async def test_update_config_with_valid_thinking_level(
        self, async_client, admin_headers, seed_llm_configs, seed_llm_models
    ):
        neon_model = next(m for m in seed_llm_models if m.name == "gemini-4-neon")
        response = await async_client.post(
            "/api/v1/llm-config",
            headers=admin_headers,
            json={
                "agent_type": "summary_feedback",
                "llm_model_id": neon_model.id,
                "thinking_level": "xhigh",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["agent_type"] == "summary_feedback"
        assert data["llm_model_name"] == "gemini-4-neon"
        assert data["thinking_level"] == "xhigh"

    async def test_invalid_thinking_level_for_model_returns_422(
        self, async_client, admin_headers, seed_llm_configs, seed_llm_models
    ):
        """Disallowed (model, thinking_level) combinations must fail with HTTP 422."""
        by_name = {m.name: m for m in seed_llm_models}

        neon_minimal = await async_client.post(
            "/api/v1/llm-config",
            headers=admin_headers,
            json={
                "agent_type": "voice_ingress",
                "llm_model_id": by_name["gemini-4-neon"].id,
                "thinking_level": "minimal",
            },
        )
        assert neon_minimal.status_code == 422

        helium_xhigh = await async_client.post(
            "/api/v1/llm-config",
            headers=admin_headers,
            json={
                "agent_type": "student_agent",
                "llm_model_id": by_name["gemini-helium"].id,
                "thinking_level": "xhigh",
            },
        )
        assert helium_xhigh.status_code == 422

    async def test_decision_model_rejected_for_non_router_agent_returns_422(
        self, async_client, admin_headers, seed_llm_configs, seed_llm_models
    ):
        """Decisions-only models must return 422 for non-router roles and 200 for student_choice_agent."""
        decision_model = next(m for m in seed_llm_models if m.name == "gemini-decision-2")

        rejected = await async_client.post(
            "/api/v1/llm-config",
            headers=admin_headers,
            json={
                "agent_type": "student_agent",
                "llm_model_id": decision_model.id,
                "thinking_level": "minimal",
            },
        )
        assert rejected.status_code == 422

        accepted = await async_client.post(
            "/api/v1/llm-config",
            headers=admin_headers,
            json={
                "agent_type": "student_choice_agent",
                "llm_model_id": decision_model.id,
                "thinking_level": "minimal",
            },
        )
        assert accepted.status_code == 200
        assert accepted.json()["llm_model_name"] == "gemini-decision-2"

    async def test_gemini_live_config_update_and_role_isolation(
        self, async_client, admin_headers, seed_llm_configs, seed_llm_models
    ):
        """Admins can update gemini_live thinking level; live and classroom models stay isolated."""
        by_name = {m.name: m for m in seed_llm_models}

        updated = await async_client.post(
            "/api/v1/llm-config",
            headers=admin_headers,
            json={
                "agent_type": "gemini_live",
                "llm_model_id": by_name["gemini-live-1"].id,
                "thinking_level": "medium",
            },
        )
        assert updated.status_code == 200
        assert updated.json()["llm_model_name"] == "gemini-live-1"
        assert updated.json()["thinking_level"] == "medium"

        invalid_level = await async_client.post(
            "/api/v1/llm-config",
            headers=admin_headers,
            json={
                "agent_type": "gemini_live",
                "llm_model_id": by_name["gemini-live-1"].id,
                "thinking_level": "xhigh",
            },
        )
        assert invalid_level.status_code == 422

        wrong_role_live = await async_client.post(
            "/api/v1/llm-config",
            headers=admin_headers,
            json={
                "agent_type": "student_agent",
                "llm_model_id": by_name["gemini-live-1"].id,
                "thinking_level": "low",
            },
        )
        assert wrong_role_live.status_code == 422

        wrong_model_on_live = await async_client.post(
            "/api/v1/llm-config",
            headers=admin_headers,
            json={
                "agent_type": "gemini_live",
                "llm_model_id": by_name["gemini-helium"].id,
                "thinking_level": "low",
            },
        )
        assert wrong_model_on_live.status_code == 422

    async def test_update_nonexistent_model_returns_404(self, async_client, admin_headers, seed_llm_configs):
        response = await async_client.post(
            "/api/v1/llm-config",
            headers=admin_headers,
            json={
                "agent_type": "student_agent",
                "llm_model_id": 99999,
            },
        )
        assert response.status_code == 404
