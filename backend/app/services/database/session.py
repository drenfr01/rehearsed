"""Session database repository (async)."""

from sqlalchemy import asc, delete
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.session import Session as ChatSession
from app.services.database.exceptions import EntityNotFoundError


class SessionRepository:
    """Async repository for Session model database operations."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session

    async def create_session(self, session_id: str, user_id: int, name: str = "") -> ChatSession:
        """Create a new chat session and flush."""
        chat_session = ChatSession(id=session_id, user_id=user_id, name=name)
        self._session.add(chat_session)
        await self._session.flush()
        await self._session.refresh(chat_session)
        logger.info("session_created", session_id=session_id, user_id=user_id, name=name)
        return chat_session

    async def delete_session(self, session_id: str) -> bool:
        """Delete a session by ID."""
        chat_session = await self._session.get(ChatSession, session_id)
        if not chat_session:
            return False
        await self._session.delete(chat_session)
        await self._session.flush()
        logger.info("session_deleted", session_id=session_id)
        return True

    async def get_session(self, session_id: str) -> ChatSession | None:
        """Get a session by ID."""
        return await self._session.get(ChatSession, session_id)

    async def get_user_sessions(self, user_id: int) -> list[ChatSession]:
        """Get all sessions belonging to a user."""
        statement = (
            select(ChatSession).where(col(ChatSession.user_id) == user_id).order_by(asc(col(ChatSession.created_at)))
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def delete_user_sessions(self, user_id: int) -> int:
        """Bulk-delete all sessions belonging to a user and return deleted row count."""
        statement = delete(ChatSession).where(col(ChatSession.user_id) == user_id)
        result = await self._session.execute(statement)
        await self._session.flush()
        deleted = result.rowcount if isinstance(result, CursorResult) and result.rowcount is not None else 0
        logger.info("user_sessions_deleted", user_id=user_id, count=deleted)
        return deleted

    async def update_session_name(self, session_id: str, name: str) -> ChatSession:
        """Update a session's display name."""
        chat_session = await self._session.get(ChatSession, session_id)
        if not chat_session:
            raise EntityNotFoundError("Session not found")
        chat_session.name = name
        await self._session.flush()
        logger.info("session_name_updated", session_id=session_id, name=name)
        return chat_session

    async def set_session_scenario(self, session_id: str, scenario_id: int) -> ChatSession:
        """Persist the transitional active scenario_id on an auth session."""
        chat_session = await self._session.get(ChatSession, session_id)
        if not chat_session:
            raise EntityNotFoundError("Session not found")
        chat_session.scenario_id = scenario_id
        await self._session.flush()
        logger.info("session_scenario_updated", session_id=session_id, scenario_id=scenario_id)
        return chat_session
