"""User database repository (async)."""

from sqlalchemy import asc, delete, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.agent import Agent, AgentPersonality
from app.models.feedback import Feedback
from app.models.scenario import Scenario
from app.models.session import Session as AuthSession
from app.models.user import User
from app.services.database.exceptions import EntityNotFoundError


class UserRepository:
    """Async repository for User model database operations."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session

    async def create_user(self, email: str, password: str, is_approved: bool = False) -> User:
        """Create a new user and flush to assign its primary key."""
        user = User(email=email, hashed_password=password, is_approved=is_approved)
        self._session.add(user)
        await self._session.flush()
        await self._session.refresh(user)
        logger.info("user_created", user_id=user.id, is_approved=is_approved)
        return user

    async def get_user(self, user_id: int) -> User | None:
        """Get a user by ID."""
        return await self._session.get(User, user_id)

    async def get_user_by_email(self, email: str) -> User | None:
        """Get a user by email address."""
        result = await self._session.execute(select(User).where(col(User.email) == email))
        return result.scalars().first()

    async def _delete_user_owned_content(self, user_id: int) -> None:
        """Bulk-delete scenarios, agents, personalities, and feedback owned by ``user_id``."""
        owned_scenarios = select(Scenario.id).where(col(Scenario.owner_id) == user_id)
        owned_personalities = select(AgentPersonality.id).where(col(AgentPersonality.owner_id) == user_id)
        await self._session.execute(
            delete(Agent).where(
                or_(
                    col(Agent.owner_id) == user_id,
                    col(Agent.scenario_id).in_(owned_scenarios),
                    col(Agent.agent_personality_id).in_(owned_personalities),
                )
            )
        )
        await self._session.execute(
            delete(Feedback).where(
                or_(col(Feedback.owner_id) == user_id, col(Feedback.scenario_id).in_(owned_scenarios))
            )
        )
        await self._session.execute(delete(Scenario).where(col(Scenario.owner_id) == user_id))
        await self._session.execute(delete(AgentPersonality).where(col(AgentPersonality.owner_id) == user_id))

    async def _delete_user_atomically(self, user_id: int, *, delete_sessions: bool = True) -> None:
        """Remove a user's owned content, auth sessions, and user row in constant O(1) queries."""
        await self._delete_user_owned_content(user_id)
        if delete_sessions:
            await self._session.execute(delete(AuthSession).where(col(AuthSession.user_id) == user_id))
        await self._session.execute(delete(User).where(col(User.id) == user_id))
        await self._session.flush()
        logger.info("user_deleted", user_id=user_id)

    async def delete_user_by_email(self, email: str) -> bool:
        """Delete a user and their dependent records by email address."""
        user = await self.get_user_by_email(email)
        if not user or user.id is None:
            return False
        await self._delete_user_atomically(user.id)
        return True

    async def get_pending_users(self) -> list[User]:
        """Get all users pending admin approval."""
        statement = select(User).where(col(User.is_approved).is_(False)).order_by(asc(col(User.created_at)))
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def approve_user(self, user_id: int) -> User:
        """Approve a user account."""
        user = await self._session.get(User, user_id)
        if not user:
            raise EntityNotFoundError("User not found")
        user.is_approved = True
        await self._session.flush()
        logger.info("user_approved", user_id=user_id)
        return user

    async def get_all_users(self) -> list[User]:
        """Get all users ordered by creation timestamp."""
        result = await self._session.execute(select(User).order_by(asc(col(User.created_at))))
        return list(result.scalars().all())

    async def update_user_email(self, user_id: int, email: str) -> User:
        """Update a user's email address."""
        user = await self._session.get(User, user_id)
        if not user:
            raise EntityNotFoundError("User not found")
        user.email = email
        await self._session.flush()
        logger.info("user_email_updated", user_id=user_id)
        return user

    async def update_user_admin_status(self, user_id: int, is_admin: bool) -> User:
        """Update a user's admin flag."""
        user = await self._session.get(User, user_id)
        if not user:
            raise EntityNotFoundError("User not found")
        user.is_admin = is_admin
        await self._session.flush()
        logger.info("user_admin_status_updated", user_id=user_id, is_admin=is_admin)
        return user

    async def delete_user(self, user_id: int, *, delete_sessions: bool = True) -> bool:
        """Delete a user and their dependent records by ID."""
        user = await self._session.get(User, user_id)
        if not user:
            return False
        await self._delete_user_atomically(user_id, delete_sessions=delete_sessions)
        return True
