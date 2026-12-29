"""Agent-LLM configuration endpoints.

Allows admins to view and update which LLM model and thinking level each agent type uses.
"""

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
)
from pydantic import BaseModel

from app.api.v1.deps import get_current_admin_user, get_uow
from app.core.limiter import limiter
from app.core.logging import logger
from app.models.agent_llm_config import AgentType, ThinkingLevel
from app.models.user import User
from app.services.database.exceptions import EntityNotFoundError
from app.services.database.uow import UnitOfWork

router = APIRouter()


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
    rows = await uow.agent_llm_config.get_all_configs_with_models()
    return [
        AgentLlmConfigResponse(
            agent_type=config.agent_type,
            llm_model_id=config.llm_model_id,
            llm_model_name=model_name,
            thinking_level=config.thinking_level,
        )
        for config, model_name in rows
    ]


@router.post("", response_model=AgentLlmConfigResponse)
@limiter.limit("30 per minute")
async def update_agent_llm_config(
    request: Request,
    body: AgentLlmConfigUpdateRequest,
    current_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> AgentLlmConfigResponse:
    """Update the LLM model and validated thinking level for an agent type."""
    try:
        config = await uow.agent_llm_config.update_config(
            agent_type=body.agent_type,
            llm_model_id=body.llm_model_id,
            thinking_level=body.thinking_level,
        )
    except EntityNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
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
