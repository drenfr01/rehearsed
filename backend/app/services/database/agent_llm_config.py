"""Agent-LLM configuration database repository (async)."""

from datetime import UTC, datetime

from sqlalchemy import asc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.agent_llm_config import AgentLlmConfig, AgentType
from app.models.llm_model import LlmModel
from app.services.database.exceptions import EntityNotFoundError


class AgentLlmConfigRepository:
    """Async repository for AgentLlmConfig database operations."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session

    async def get_all_configs(self) -> list[AgentLlmConfig]:
        """Get all agent-to-LLM configurations ordered by agent type."""
        result = await self._session.execute(select(AgentLlmConfig).order_by(asc(col(AgentLlmConfig.agent_type))))
        return list(result.scalars().all())

    async def get_config(self, agent_type: AgentType | str) -> AgentLlmConfig | None:
        """Get the LLM configuration for a specific agent type."""
        resolved_type = AgentType(agent_type) if isinstance(agent_type, str) else agent_type
        result = await self._session.execute(
            select(AgentLlmConfig).where(col(AgentLlmConfig.agent_type) == resolved_type)
        )
        return result.scalars().first()

    async def get_model_name_for_agent(self, agent_type: AgentType | str) -> str | None:
        """Get the configured LLM model name for a specific agent type."""
        resolved_type = AgentType(agent_type) if isinstance(agent_type, str) else agent_type
        statement = (
            select(LlmModel.name)
            .join(AgentLlmConfig, col(AgentLlmConfig.llm_model_id) == col(LlmModel.id))
            .where(col(AgentLlmConfig.agent_type) == resolved_type)
        )
        result = await self._session.execute(statement)
        return result.scalars().first()

    async def get_all_model_names(self) -> dict[str, str]:
        """Get a mapping of agent_type value -> model name for all configured agents."""
        statement = select(AgentLlmConfig.agent_type, LlmModel.name).join(
            LlmModel,
            col(AgentLlmConfig.llm_model_id) == col(LlmModel.id),
        )
        result = await self._session.execute(statement)
        return {row[0].value if isinstance(row[0], AgentType) else str(row[0]): row[1] for row in result.all()}

    async def get_all_configs_with_models(self) -> list[tuple[AgentLlmConfig, str]]:
        """Get all agent-to-LLM configurations paired with model names in a single JOIN query."""
        statement = (
            select(AgentLlmConfig, LlmModel.name)
            .join(LlmModel, col(AgentLlmConfig.llm_model_id) == col(LlmModel.id))
            .order_by(asc(col(AgentLlmConfig.agent_type)))
        )
        result = await self._session.execute(statement)
        return [(row[0], row[1]) for row in result.all()]

    async def update_config(self, agent_type: AgentType | str, llm_model_id: int) -> AgentLlmConfig:
        """Upsert the LLM mapping for an agent type."""
        resolved_type = AgentType(agent_type) if isinstance(agent_type, str) else agent_type
        llm_model = await self._session.get(LlmModel, llm_model_id)
        if not llm_model:
            raise EntityNotFoundError("LLM model not found")

        config = await self.get_config(resolved_type)
        if config:
            config.llm_model_id = llm_model_id
            config.updated_at = datetime.now(UTC)
            await self._session.flush()
        else:
            config = AgentLlmConfig(agent_type=resolved_type, llm_model_id=llm_model_id)
            self._session.add(config)
            await self._session.flush()
            await self._session.refresh(config)

        logger.info(
            "agent_llm_config_updated",
            agent_type=resolved_type.value,
            llm_model_id=llm_model_id,
            model_name=llm_model.name,
        )
        return config
