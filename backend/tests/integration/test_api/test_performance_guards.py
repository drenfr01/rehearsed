"""Deterministic query-count and connection-pool concurrency guards."""

import asyncio
import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool
from sqlmodel import Session

from app.api.v1.deps import get_classroom_orchestrator, get_summary_feedback_generator
from app.core.config import settings
from app.core.limiter import limiter
from app.main import app
from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.agent_llm_config import AgentLlmConfig, AgentType
from app.models.llm_model import LlmModel
from app.models.scenario import Scenario
from app.models.session import Session as ChatSession
from app.models.simulation import OrchestratorBackend, SimulationSession
from app.models.user import User
from app.schemas.feedback import SummaryFeedbackResponse
from app.services.database import build_database_url, database_service
from app.utils.auth import create_access_token

_IGNORED_SQL_PREFIXES = (
    "SAVEPOINT",
    "RELEASE SAVEPOINT",
    "ROLLBACK TO SAVEPOINT",
    "PRAGMA",
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
)


@contextmanager
def assert_max_queries(engine: AsyncEngine, max_queries: int) -> Generator[list[str]]:
    """Fail if the wrapped block executes more than ``max_queries`` data SQL statements."""
    queries: list[str] = []

    def _record(_conn, _cursor, statement: str, _params, _context, _executemany) -> None:
        normalized = statement.strip().upper()
        if not normalized.startswith(_IGNORED_SQL_PREFIXES):
            queries.append(statement.strip())

    sync_engine = engine.sync_engine
    event.listen(sync_engine, "before_cursor_execute", _record)
    try:
        yield queries
    finally:
        event.remove(sync_engine, "before_cursor_execute", _record)

    if len(queries) > max_queries:
        formatted = "\n  - ".join(queries)
        raise AssertionError(f"Expected at most {max_queries} queries, executed {len(queries)}:\n  - {formatted}")


def _make_small_pool_engine(test_database_url: str) -> AsyncEngine:
    """Create a tiny queued async pool (size=2, no overflow) to expose leaked connections."""
    async_url = build_database_url(async_driver=True)
    kwargs: dict[str, object] = {
        "poolclass": AsyncAdaptedQueuePool,
        "pool_size": 2,
        "max_overflow": 0,
        "pool_timeout": 1.5,
    }
    if test_database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_async_engine(async_url, **kwargs)


def _seed_pool_test_context(sync_db_session: Session) -> tuple[Scenario, SimulationSession, dict[str, str]]:
    """Commit a user, auth session, simulation run, and global scenario for pool tests."""
    user = User(
        email=f"pool-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password=User.hash_password("ValidPassword123!"),
        is_approved=True,
    )
    sync_db_session.add(user)
    sync_db_session.commit()
    sync_db_session.refresh(user)

    scenario = Scenario(
        name="Pool Guard Scenario",
        description="Pool guard scenario description",
        overview="Pool guard scenario overview",
        system_instructions="Pool guard system instructions",
        initial_prompt="Hello class!",
        teaching_objectives="Verify connection release",
    )
    sync_db_session.add(scenario)
    sync_db_session.flush()
    chat_session = ChatSession(
        id=str(uuid.uuid4()),
        user_id=user.id,
        name="Pool Guard Session",
    )
    run = SimulationSession(
        id=str(uuid.uuid4()),
        user_id=user.id,
        scenario_id=scenario.id,
        orchestrator_backend=OrchestratorBackend.ADK,
        research_subject_id="subj_pool_guard",
        app_version="test",
        prompt_template_version="v1",
    )
    sync_db_session.add_all([chat_session, run])
    sync_db_session.commit()
    sync_db_session.refresh(scenario)
    sync_db_session.refresh(run)

    token = create_access_token(str(chat_session.id), token_type="session").access_token
    return scenario, run, {"Authorization": f"Bearer {token}"}


@pytest.mark.integration
@pytest.mark.asyncio
class TestQueryCountBudgets:
    """Guard hot endpoints against N+1 loops and duplicate queries."""

    async def test_get_llm_configs_avoids_n_plus_1(
        self,
        async_client: AsyncClient,
        admin_headers: dict[str, str],
        db_session: AsyncSession,
        async_test_engine: AsyncEngine,
    ):
        """GET /api/v1/llm-config fetches configs and model names via a single JOIN."""
        agent_types = (
            AgentType.STUDENT_AGENT,
            AgentType.STUDENT_CHOICE_AGENT,
            AgentType.INLINE_FEEDBACK,
            AgentType.SUMMARY_FEEDBACK,
        )
        models = [LlmModel(name=f"guard-model-{idx}-{uuid.uuid4().hex[:6]}") for idx in range(len(agent_types))]
        db_session.add_all(models)
        await db_session.commit()
        for model in models:
            await db_session.refresh(model)

        for agent_type, model in zip(agent_types, models, strict=True):
            db_session.add(AgentLlmConfig(agent_type=agent_type, llm_model_id=model.id))
        await db_session.commit()

        with assert_max_queries(async_test_engine, max_queries=4):
            response = await async_client.get("/api/v1/llm-config", headers=admin_headers)

        assert response.status_code == 200
        assert len(response.json()) == 4

    async def test_delete_user_bulk_deletes_sessions(
        self,
        async_client: AsyncClient,
        admin_headers: dict[str, str],
        db_session: AsyncSession,
        async_test_engine: AsyncEngine,
    ):
        """DELETE /api/v1/admin/users/{id} bulk-deletes sessions instead of looping per row."""
        target = User(
            email=f"bulkdel-{uuid.uuid4().hex[:8]}@example.com",
            hashed_password=User.hash_password("ValidPassword123!"),
            is_approved=True,
        )
        db_session.add(target)
        await db_session.commit()
        await db_session.refresh(target)

        for idx in range(5):
            db_session.add(ChatSession(id=str(uuid.uuid4()), user_id=target.id, name=f"Session {idx}"))
        await db_session.commit()

        # O(1) query budget: auth + user lookup + bulk deletes for sessions, owned content, and user
        with assert_max_queries(async_test_engine, max_queries=10):
            response = await async_client.delete(f"/api/v1/admin/users/{target.id}", headers=admin_headers)

        assert response.status_code == 200

    async def test_get_scenario_agents_eager_loads_relationships(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        test_scenario: Scenario,
        async_test_engine: AsyncEngine,
    ):
        """GET /api/v1/scenario/{id}/agents uses selectinload instead of N+1 per agent."""
        voices = [AgentVoice(voice_name=f"GuardVoice-{idx}-{uuid.uuid4().hex[:6]}") for idx in range(4)]
        personalities = [
            AgentPersonality(name=f"GuardPers-{idx}", personality_description="Curious student persona.")
            for idx in range(4)
        ]
        db_session.add_all([*voices, *personalities])
        await db_session.commit()
        for voice in voices:
            await db_session.refresh(voice)
        for personality in personalities:
            await db_session.refresh(personality)

        for idx in range(4):
            db_session.add(
                Agent(
                    id=f"guard-scen-agent-{idx}-{uuid.uuid4().hex[:6]}",
                    name=f"Student {idx}",
                    scenario_id=test_scenario.id,
                    agent_personality_id=personalities[idx].id,
                    voice_id=voices[idx].id,
                )
            )
        await db_session.commit()

        with assert_max_queries(async_test_engine, max_queries=7):
            response = await async_client.get(f"/api/v1/scenario/{test_scenario.id}/agents")

        assert response.status_code == 200
        assert len(response.json()) == 4

    async def test_admin_list_agents_eager_loads_relationships(
        self,
        async_client: AsyncClient,
        admin_headers: dict[str, str],
        db_session: AsyncSession,
        test_scenario: Scenario,
        async_test_engine: AsyncEngine,
    ):
        """GET /api/v1/admin/agents eager-loads voice and personality without N+1."""
        voices = [AgentVoice(voice_name=f"AdminGuardVoice-{idx}-{uuid.uuid4().hex[:6]}") for idx in range(4)]
        personalities = [
            AgentPersonality(name=f"AdminGuardPers-{idx}", personality_description="Engaged student persona.")
            for idx in range(4)
        ]
        db_session.add_all([*voices, *personalities])
        await db_session.commit()
        for voice in voices:
            await db_session.refresh(voice)
        for personality in personalities:
            await db_session.refresh(personality)

        for idx in range(4):
            db_session.add(
                Agent(
                    id=f"guard-admin-agent-{idx}-{uuid.uuid4().hex[:6]}",
                    name=f"Admin Student {idx}",
                    scenario_id=test_scenario.id,
                    agent_personality_id=personalities[idx].id,
                    voice_id=voices[idx].id,
                )
            )
        await db_session.commit()

        with assert_max_queries(async_test_engine, max_queries=6):
            response = await async_client.get("/api/v1/admin/agents", headers=admin_headers)

        assert response.status_code == 200
        assert len(response.json()) == 4


@pytest.mark.integration
@pytest.mark.asyncio
class TestPoolReleaseAndConcurrency:
    """Verify slow AI routes release DB connections before external I/O and don't block the loop."""

    async def test_session_messages_does_not_deadlock_small_pool_under_concurrent_nested_uow(
        self,
        sync_db_session: Session,
        test_database_url: str,
        async_test_engine: AsyncEngine,
    ):
        """6 concurrent /sessions/{id}/messages calls (with nested UoW) + 2 /avatars succeed on a 2-connection pool."""
        scenario, run, headers = _seed_pool_test_context(sync_db_session)
        small_engine = _make_small_pool_engine(test_database_url)
        database_service.set_async_engine(small_engine)

        class _SlowSnapshotOrchestrator:
            async def get_session_snapshot(self, run_id: str, user_id: int) -> dict:
                del run_id, user_id
                await asyncio.sleep(0.12)
                async with database_service.unit_of_work() as uow:
                    await uow.scenarios.get_scenario(scenario.id)
                return {"messages": [], "inline_feedback": []}

        app.dependency_overrides[get_classroom_orchestrator] = lambda: _SlowSnapshotOrchestrator()
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                start = time.perf_counter()
                msg_tasks = [client.get(f"/api/v1/sessions/{run.id}/messages", headers=headers) for _ in range(6)]
                avatar_tasks = [client.get("/api/v1/avatars") for _ in range(2)]
                responses = await asyncio.gather(*msg_tasks, *avatar_tasks)
                elapsed = time.perf_counter() - start
        finally:
            app.dependency_overrides.clear()
            database_service.set_async_engine(async_test_engine)
            await small_engine.dispose()

        assert all(resp.status_code == 200 for resp in responses)
        assert elapsed < 1.0

    async def test_summary_feedback_releases_db_connection_before_llm_call(
        self,
        sync_db_session: Session,
        test_database_url: str,
        async_test_engine: AsyncEngine,
    ):
        """6 concurrent /summary-feedback calls (with nested UoW) succeed on a 2-connection pool."""
        scenario, run, headers = _seed_pool_test_context(sync_db_session)
        small_engine = _make_small_pool_engine(test_database_url)
        database_service.set_async_engine(small_engine)

        summary = SummaryFeedbackResponse(
            lesson_summary="Summary",
            key_moments="Moments",
            overall_feedback="Overall",
            your_strengths="Strengths",
            areas_for_growth="Growth",
            next_steps="Steps",
            celebration="Celebration",
        )

        class _FastSnapshotOrchestrator:
            async def get_session_snapshot(self, _run_id: str, _user_id: int) -> dict:
                return {"messages": [{"author": "user", "text": "Hi", "metadata": {}}], "inline_feedback": []}

        async def _fake_summary_feedback(*args, **kwargs) -> SummaryFeedbackResponse:
            await asyncio.sleep(0.12)
            async with database_service.unit_of_work() as uow:
                await uow.scenarios.get_scenario(scenario.id)
            return summary

        app.dependency_overrides[get_classroom_orchestrator] = lambda: _FastSnapshotOrchestrator()
        app.dependency_overrides[get_summary_feedback_generator] = lambda: AsyncMock(
            side_effect=_fake_summary_feedback
        )
        limiter.reset()
        try:
            with patch.dict(settings.RATE_LIMIT_ENDPOINTS, {"create_session_summary_feedback": ["20 per minute"]}):
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                    start = time.perf_counter()
                    tasks = [
                        client.post(f"/api/v1/sessions/{run.id}/summary-feedback", headers=headers) for _ in range(6)
                    ]
                    responses = await asyncio.gather(*tasks)
                    elapsed = time.perf_counter() - start
        finally:
            app.dependency_overrides.clear()
            limiter.reset()
            database_service.set_async_engine(async_test_engine)
            await small_engine.dispose()

        assert all(resp.status_code == 200 for resp in responses)
        assert elapsed < 1.0
