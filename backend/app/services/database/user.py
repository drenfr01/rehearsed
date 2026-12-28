"""User database repository (async)."""

from fastapi import HTTPException
from sqlalchemy import asc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.user import User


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

    async def delete_user_by_email(self, email: str) -> bool:
        """Delete a user by email address."""
        user = await self.get_user_by_email(email)
        if not user:
            return False
        user_id = user.id
        await self._session.delete(user)
        await self._session.flush()
        logger.info("user_deleted", user_id=user_id)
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
            raise HTTPException(status_code=404, detail="User not found")
        user.is_approved = True
        self._session.add(user)
        await self._session.flush()
        await self._session.refresh(user)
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
            raise HTTPException(status_code=404, detail="User not found")
        user.email = email
        self._session.add(user)
        await self._session.flush()
        await self._session.refresh(user)
        logger.info("user_email_updated", user_id=user_id)
        return user

    async def update_user_admin_status(self, user_id: int, is_admin: bool) -> User:
        """Update a user's admin flag."""
        user = await self._session.get(User, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        user.is_admin = is_admin
        self._session.add(user)
        await self._session.flush()
        await self._session.refresh(user)
        logger.info("user_admin_status_updated", user_id=user_id, is_admin=is_admin)
        return user

    async def delete_user(self, user_id: int) -> bool:
        """Delete a user by ID."""
        user = await self._session.get(User, user_id)
        if not user:
            return False
        await self._session.delete(user)
        await self._session.flush()
        logger.info("user_deleted", user_id=user_id)
        return True
