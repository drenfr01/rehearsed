"""Async Unit of Work bundling all repositories onto a single AsyncSession."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.database.agent import AgentRepository
from app.services.database.agent_llm_config import AgentLlmConfigRepository
from app.services.database.avatar import AvatarRepository
from app.services.database.feedback import FeedbackRepository
from app.services.database.llm_model import LlmModelRepository
from app.services.database.scenario import ScenarioRepository
from app.services.database.session import SessionRepository
from app.services.database.user import UserRepository

if TYPE_CHECKING:
    from app.services.database.base import DatabaseService


class UnitOfWork:
    """Request-scoped Unit of Work exposing async repositories over one session."""

    def __init__(self, session: AsyncSession, db_service: DatabaseService | None = None) -> None:
        """Bind all repositories to the provided async SQLAlchemy session."""
        self.session = session
        self.users = UserRepository(session)
        self.sessions = SessionRepository(session)
        self.scenarios = ScenarioRepository(session, db_service=db_service)
        self.agents = AgentRepository(session)
        self.avatars = AvatarRepository(session)
        self.feedback = FeedbackRepository(session)
        self.llm_models = LlmModelRepository(session)
        self.agent_llm_config = AgentLlmConfigRepository(session)

    async def flush(self) -> None:
        """Flush pending ORM changes without committing."""
        await self.session.flush()

    async def commit(self) -> None:
        """Commit the current transaction."""
        await self.session.commit()

    async def rollback(self) -> None:
        """Roll back the current transaction."""
        await self.session.rollback()
