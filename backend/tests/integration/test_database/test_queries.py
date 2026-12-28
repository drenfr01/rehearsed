"""Integration tests for async UnitOfWork repositories and transaction semantics."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.agent_llm_config import AgentLlmConfig, AgentType
from app.models.feedback import Feedback, FeedbackType
from app.models.llm_model import LlmModel
from app.models.scenario import Scenario
from app.models.session import Session as ChatSession
from app.models.user import User
from app.services.database import UnitOfWork, database_service
from app.services.database.params import AgentUpdateData


def unique_email(prefix: str = "test") -> str:
    """Generate a unique email address for testing."""
    unique_id = str(uuid.uuid4()).replace("-", "")[:8]
    return f"{prefix}-{unique_id}@example.com"


@pytest.mark.integration
@pytest.mark.asyncio
class TestDatabaseService:
    """Test async repository operations via UnitOfWork."""

    async def test_create_user(self, db_session: AsyncSession):
        """Creating a user via UnitOfWork persists it inside the transaction."""
        email = unique_email("dbservice")
        async with database_service.unit_of_work() as uow:
            user = await uow.users.create_user(
                email=email,
                password=User.hash_password("password123"),
                is_approved=True,
            )

        assert user.email == email
        assert user.is_approved is True

    async def test_get_user_by_email(self, db_session: AsyncSession, test_user: User):
        """Fetching an existing user by email returns the matching record."""
        uow = UnitOfWork(db_session, db_service=database_service)
        user = await uow.users.get_user_by_email(test_user.email)

        assert user is not None
        assert user.email == test_user.email
        assert user.id == test_user.id

    async def test_get_user_by_email_nonexistent(self, db_session: AsyncSession):
        """Fetching a missing email returns None."""
        uow = UnitOfWork(db_session, db_service=database_service)
        assert await uow.users.get_user_by_email("nonexistent@example.com") is None

    async def test_delete_user(self, db_session: AsyncSession, test_user: User):
        """Deleting a user via UnitOfWork removes it from subsequent reads."""
        async with database_service.unit_of_work() as uow:
            assert await uow.users.delete_user(test_user.id) is True

        async with database_service.unit_of_work() as uow:
            assert await uow.users.get_user(test_user.id) is None

    async def test_uow_atomic_rollback_on_error(self, db_session: AsyncSession):
        """An exception mid-UnitOfWork rolls back earlier flushed writes."""
        email = unique_email("rollback")
        with pytest.raises(RuntimeError, match="mid-tx failure"):
            async with database_service.unit_of_work() as uow:
                await uow.users.create_user(
                    email=email,
                    password=User.hash_password("password123"),
                    is_approved=True,
                )
                raise RuntimeError("mid-tx failure")

        async with database_service.unit_of_work() as uow:
            assert await uow.users.get_user_by_email(email) is None

    async def test_copy_scenario_copies_children_atomically(
        self,
        db_session: AsyncSession,
        test_user: User,
        test_scenario: Scenario,
        test_agent_personality: AgentPersonality,
        test_agent: Agent,
    ):
        """copy_scenario_to_user clones scenario, agents, and feedback in one transaction."""
        fb = Feedback(
            feedback_type=FeedbackType.INLINE,
            scenario_id=test_scenario.id,
            objective="Obj",
            instructions="Inst",
            constraints="Cons",
            context="Ctx",
            output_format="text",
        )
        db_session.add(fb)
        await db_session.commit()

        async with database_service.unit_of_work() as uow:
            copied = await uow.scenarios.copy_scenario_to_user(
                test_scenario.id,
                test_user.id,
                copy_agents=True,
                copy_feedback=True,
            )

        async with database_service.unit_of_work() as uow:
            agents = await uow.agents.get_agents_by_scenario(copied.id)
            feedbacks = await uow.feedback.get_user_local_feedback(test_user.id)

        assert copied.owner_id == test_user.id
        assert copied.teaching_objectives == test_scenario.teaching_objectives
        assert len(agents) == 1
        assert agents[0].owner_id == test_user.id
        assert any(f.scenario_id == copied.id for f in feedbacks)

    async def test_update_agent_refreshes_relationships_within_same_uow(
        self,
        db_session: AsyncSession,
        test_scenario: Scenario,
        test_agent_personality: AgentPersonality,
    ):
        """update_agent refreshes voice relationship even when already loaded in the identity map."""
        voice_a = AgentVoice(voice_name=f"VoiceA-{uuid.uuid4().hex[:6]}")
        voice_b = AgentVoice(voice_name=f"VoiceB-{uuid.uuid4().hex[:6]}")
        db_session.add_all([voice_a, voice_b])
        await db_session.commit()
        await db_session.refresh(voice_a)
        await db_session.refresh(voice_b)

        agent = Agent(
            id=f"refresh-agent-{uuid.uuid4().hex[:8]}",
            name="Refresh Agent",
            scenario_id=test_scenario.id,
            agent_personality_id=test_agent_personality.id,
            voice_id=voice_a.id,
        )
        db_session.add(agent)
        await db_session.commit()

        async with database_service.unit_of_work() as uow:
            loaded = await uow.agents.get_agent(agent.id)
            assert loaded is not None
            assert loaded.voice is not None
            assert loaded.voice.voice_name == voice_a.voice_name

            updated = await uow.agents.update_agent(agent.id, AgentUpdateData(voice_id=voice_b.id))
            assert updated.voice is not None
            assert updated.voice.voice_name == voice_b.voice_name

            cleared = await uow.agents.update_agent(agent.id, AgentUpdateData(clear_voice=True))
            assert cleared.voice is None

    async def test_delete_user_sessions_bulk(self, db_session: AsyncSession, test_user: User):
        """delete_user_sessions removes all sessions for target user without touching others."""
        other_user = User(
            email=unique_email("other"),
            hashed_password=User.hash_password("password123"),
            is_approved=True,
        )
        db_session.add(other_user)
        await db_session.commit()
        await db_session.refresh(other_user)

        for idx in range(3):
            db_session.add(ChatSession(id=str(uuid.uuid4()), user_id=test_user.id, name=f"S{idx}"))
        other_session = ChatSession(id=str(uuid.uuid4()), user_id=other_user.id, name="Other")
        db_session.add(other_session)
        await db_session.commit()

        async with database_service.unit_of_work() as uow:
            deleted_count = await uow.sessions.delete_user_sessions(test_user.id)

        assert deleted_count == 3
        async with database_service.unit_of_work() as uow:
            assert await uow.sessions.get_user_sessions(test_user.id) == []
            assert await uow.sessions.get_session(other_session.id) is not None

    async def test_get_all_configs_with_models_returns_joined_names(self, db_session: AsyncSession):
        """get_all_configs_with_models returns (config, model_name) pairs in a single JOIN query."""
        model = LlmModel(name=f"test-model-{uuid.uuid4().hex[:6]}")
        db_session.add(model)
        await db_session.commit()
        await db_session.refresh(model)

        cfg = AgentLlmConfig(agent_type=AgentType.STUDENT_AGENT, llm_model_id=model.id)
        db_session.add(cfg)
        await db_session.commit()

        async with database_service.unit_of_work() as uow:
            rows = await uow.agent_llm_config.get_all_configs_with_models()

        matching = [(c, name) for c, name in rows if c.agent_type == AgentType.STUDENT_AGENT]
        assert len(matching) == 1
        assert matching[0][1] == model.name
