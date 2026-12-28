"""LLM model endpoints.

Provides a read-only list of available LLM models and supported thinking levels.
Requires admin authentication.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPBearer
from pydantic import BaseModel

from app.api.v1.admin import get_current_admin_user
from app.api.v1.deps import get_uow
from app.core.limiter import limiter
from app.models.agent_llm_config import ThinkingLevel, get_allowed_thinking_levels
from app.models.user import User
from app.services.database.uow import UnitOfWork

router = APIRouter()
security = HTTPBearer()


class LlmModelResponse(BaseModel):
    """Response model for LLM models."""

    id: int
    name: str
    allowed_thinking_levels: list[ThinkingLevel]


@router.get("", response_model=list[LlmModelResponse])
@limiter.limit("30 per minute")
async def get_llm_models(
    request: Request,
    current_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[LlmModelResponse]:
    """Get all available LLM models with their supported thinking levels."""
    models = await uow.llm_models.get_all_models()
    return [
        LlmModelResponse(
            id=m.id,
            name=m.name,
            allowed_thinking_levels=list(get_allowed_thinking_levels(m.name)),
        )
        for m in models
        if m.id is not None
    ]
