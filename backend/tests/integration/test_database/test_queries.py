"""Integration tests for async UnitOfWork repositories and transaction semantics."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent, AgentPersonality
from app.models.feedback import Feedback, FeedbackType
from app.models.scenario import Scenario
from app.models.user import User
from app.services.database import UnitOfWork, database_service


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
