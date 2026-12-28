"""Agent-LLM configuration database repository (async)."""

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import asc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.agent_llm_config import (
    AgentLlmConfig,
    AgentType,
    ThinkingLevel,
    get_allowed_thinking_levels,
)
from app.models.llm_model import LlmModel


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

    async def get_all_configs_with_models(self) -> dict[str, dict[str, str]]:
        """Get ``agent_type -> {model_name, thinking_level}`` for snapshotting and runtime reads."""
        statement = select(AgentLlmConfig.agent_type, LlmModel.name, AgentLlmConfig.thinking_level).join(
            LlmModel,
            col(AgentLlmConfig.llm_model_id) == col(LlmModel.id),
        )
        result = await self._session.execute(statement)
        snapshot: dict[str, dict[str, str]] = {}
        for agent_type, model_name, thinking_level in result.all():
            key = agent_type.value if isinstance(agent_type, AgentType) else str(agent_type)
            level = thinking_level.value if isinstance(thinking_level, ThinkingLevel) else str(thinking_level)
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
            raise HTTPException(status_code=404, detail="LLM model not found")

        allowed = get_allowed_thinking_levels(llm_model.name)
        config = await self.get_config(resolved_type)

        if thinking_level is not None:
            if thinking_level not in allowed:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"Thinking level '{thinking_level.value}' is not supported for model '{llm_model.name}'. "
                        f"Allowed: {[lvl.value for lvl in allowed]}"
                    ),
                )
            resolved_level = thinking_level
        elif config is not None and config.thinking_level in allowed:
            resolved_level = config.thinking_level
        else:
            resolved_level = allowed[0]

        if config:
            config.llm_model_id = llm_model_id
            config.thinking_level = resolved_level
            config.updated_at = datetime.now(UTC)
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
