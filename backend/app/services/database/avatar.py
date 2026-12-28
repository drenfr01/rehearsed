"""Avatar database repository (async)."""

from sqlalchemy import asc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.models.avatar import Avatar


class AvatarRepository:
    """Async repository for Avatar database operations."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session

    async def get_all_avatars(self) -> list[Avatar]:
        """Get all available avatars ordered by name."""
        result = await self._session.execute(select(Avatar).order_by(asc(col(Avatar.name))))
        return list(result.scalars().all())

    async def get_avatar(self, avatar_id: int) -> Avatar | None:
        """Get a specific avatar by ID."""
        return await self._session.get(Avatar, avatar_id)

    async def get_avatar_by_name(self, name: str) -> Avatar | None:
        """Get a specific avatar by name."""
        result = await self._session.execute(select(Avatar).where(col(Avatar.name) == name))
        return result.scalars().first()
