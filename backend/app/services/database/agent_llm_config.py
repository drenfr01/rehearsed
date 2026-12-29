"""Agent-LLM configuration database repository (async)."""

from datetime import UTC, datetime

from sqlalchemy import asc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.agent_llm_config import (
    AgentLlmConfig,
    AgentType,
    ThinkingLevel,
    get_allowed_thinking_levels,
    validate_model_for_agent_type,
)
from app.models.llm_model import LlmModel
from app.services.database.exceptions import EntityNotFoundError


def _resolve_thinking_level(
    model_name: str,
    requested: ThinkingLevel | None,
    existing: AgentLlmConfig | None,
) -> ThinkingLevel:
    """Validate an explicit thinking level or preserve/clamp the existing level for ``model_name``."""
    allowed = get_allowed_thinking_levels(model_name)
    if requested is not None:
        if requested not in allowed:
            raise ValueError(
                f"Thinking level '{requested.value}' is not supported for model '{model_name}'. "
                f"Allowed: {[lvl.value for lvl in allowed]}"
            )
        return requested
    if existing is not None and existing.thinking_level in allowed:
        return existing.thinking_level
    return allowed[0]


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

    async def get_config_snapshot(self) -> dict[str, dict[str, str]]:
        """Get ``agent_type -> {model_name, thinking_level}`` for run snapshotting."""
        rows = await self.get_all_configs_with_models()
        snapshot: dict[str, dict[str, str]] = {}
        for config, model_name in rows:
            key = config.agent_type.value if isinstance(config.agent_type, AgentType) else str(config.agent_type)
            level = (
                config.thinking_level.value
                if isinstance(config.thinking_level, ThinkingLevel)
                else str(config.thinking_level)
            )
            snapshot[key] = {"model_name": model_name, "thinking_level": level}
        return snapshot

    async def update_config(
        self,
        agent_type: AgentType | str,
        llm_model_id: int,
        thinking_level: ThinkingLevel | None = None,
    ) -> AgentLlmConfig:
        """Upsert the LLM model and validated thinking level for an agent type."""
        resolved_type = AgentType(agent_type) if isinstance(agent_type, str) else agent_type
        llm_model = await self._session.get(LlmModel, llm_model_id)
        if not llm_model:
            raise EntityNotFoundError("LLM model not found")

        validate_model_for_agent_type(llm_model.name, resolved_type)
        config = await self.get_config(resolved_type)
        resolved_level = _resolve_thinking_level(llm_model.name, thinking_level, config)

        if config:
            config.llm_model_id = llm_model_id
            config.thinking_level = resolved_level
            config.updated_at = datetime.now(UTC)
            await self._session.flush()
        else:
            config = AgentLlmConfig(
                agent_type=resolved_type,
                llm_model_id=llm_model_id,
                thinking_level=resolved_level,
            )
            self._session.add(config)
            await self._session.flush()
            await self._session.refresh(config)

        logger.info(
            "agent_llm_config_updated",
            agent_type=resolved_type.value,
            llm_model_id=llm_model_id,
            model_name=llm_model.name,
            thinking_level=resolved_level.value,
        )
        return config
