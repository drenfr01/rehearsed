"""LLM model database repository (async)."""

from sqlalchemy import asc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.models.llm_model import LlmModel


class LlmModelRepository:
    """Async repository for LlmModel database operations."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session

    async def get_all_models(self) -> list[LlmModel]:
        """Get all available LLM models ordered by name."""
        result = await self._session.execute(select(LlmModel).order_by(asc(col(LlmModel.name))))
        return list(result.scalars().all())

    async def get_model(self, model_id: int) -> LlmModel | None:
        """Get a specific LLM model by ID."""
        return await self._session.get(LlmModel, model_id)

    async def get_model_by_name(self, name: str) -> LlmModel | None:
        """Get a specific LLM model by name."""
        result = await self._session.execute(select(LlmModel).where(col(LlmModel.name) == name))
        return result.scalars().first()
