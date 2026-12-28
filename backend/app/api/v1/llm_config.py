"""Agent-LLM configuration endpoints.

Allows admins to view and update which LLM model and thinking level each agent type uses.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel

from app.api.v1.admin import get_current_admin_user
from app.api.v1.deps import get_uow
from app.core.limiter import limiter
from app.core.logging import logger
from app.models.agent_llm_config import AgentType, ThinkingLevel
from app.models.user import User
from app.services.database.uow import UnitOfWork

router = APIRouter()
security = HTTPBearer()


class AgentLlmConfigResponse(BaseModel):
    """Response model for an agent-to-LLM configuration."""

    agent_type: AgentType
    llm_model_id: int
    llm_model_name: str
    thinking_level: ThinkingLevel


class AgentLlmConfigUpdateRequest(BaseModel):
    """Request model for updating an agent-to-LLM configuration."""

    agent_type: AgentType
    llm_model_id: int
    thinking_level: ThinkingLevel | None = None


@router.get("", response_model=list[AgentLlmConfigResponse])
@limiter.limit("30 per minute")
async def get_agent_llm_configs(
    request: Request,
    current_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[AgentLlmConfigResponse]:
    """Get all agent-to-LLM configurations."""
    configs = await uow.agent_llm_config.get_all_configs()
    result: list[AgentLlmConfigResponse] = []
    for c in configs:
        model = await uow.llm_models.get_model(c.llm_model_id)
        result.append(
            AgentLlmConfigResponse(
                agent_type=c.agent_type,
                llm_model_id=c.llm_model_id,
                llm_model_name=model.name if model else "unknown",
                thinking_level=c.thinking_level,
            )
        )
    return result


@router.post("", response_model=AgentLlmConfigResponse)
@limiter.limit("30 per minute")
async def update_agent_llm_config(
    request: Request,
    body: AgentLlmConfigUpdateRequest,
    current_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> AgentLlmConfigResponse:
    """Update the LLM model and validated thinking level for an agent type."""
    config = await uow.agent_llm_config.update_config(
        agent_type=body.agent_type,
        llm_model_id=body.llm_model_id,
        thinking_level=body.thinking_level,
    )
    model = await uow.llm_models.get_model(config.llm_model_id)
    logger.info(
        "llm_config_updated_by_admin",
        admin_user_id=current_user.id,
        agent_type=str(body.agent_type),
        new_model=model.name if model else "unknown",
        thinking_level=str(config.thinking_level),
    )

    return AgentLlmConfigResponse(
        agent_type=config.agent_type,
        llm_model_id=config.llm_model_id,
        llm_model_name=model.name if model else "unknown",
        thinking_level=config.thinking_level,
    )
