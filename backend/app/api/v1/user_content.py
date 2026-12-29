"""User content endpoints for managing user-local scenarios, agents, personalities, and feedback."""

from fastapi import APIRouter, Depends, Request

from app.api.v1.deps import get_approved_user, get_content_service, get_uow
from app.core.config import settings
from app.core.limiter import limiter
from app.core.logging import logger
from app.models.user import User
from app.schemas.agent import (
    AgentCreate,
    AgentPersonalityCreate,
    AgentPersonalityResponse,
    AgentPersonalityUpdate,
    AgentResponse,
    AgentUpdate,
    AgentVoiceResponse,
    DeleteAgentPersonalityResponse,
    DeleteAgentResponse,
)
from app.schemas.feedback import (
    DeleteFeedbackResponse,
    FeedbackCreate,
    FeedbackResponse,
    FeedbackUpdate,
)
from app.schemas.scenario import (
    DeleteScenarioResponse,
    ScenarioAdminResponse,
    ScenarioCreateRequest,
    ScenarioUpdateRequest,
)
from app.services.content_service import ContentActor, ContentService
from app.services.database.uow import UnitOfWork

router = APIRouter()


# ========== AgentVoice Endpoints ==========


@router.get("/agent-voices", response_model=list[AgentVoiceResponse], tags=["agents"])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("get_all_agent_voices", ["10 per minute"])[0])
async def get_agent_voices(
    request: Request,
    user: User = Depends(get_approved_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[AgentVoiceResponse]:
    """Get all available agent voices."""
    voices = await uow.agents.get_all_agent_voices()
    return [AgentVoiceResponse(id=v.id, voice_name=v.voice_name) for v in voices if v.id is not None]


# ========== Scenario Endpoints ==========


@router.get("/scenarios", response_model=list[ScenarioAdminResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("get_all_scenarios", ["10 per minute"])[0])
async def list_my_scenarios(
    request: Request,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> list[ScenarioAdminResponse]:
    """List the caller's local scenarios."""
    return await content.list_scenarios(actor=ContentActor.for_user(user))


@router.post("/scenarios", response_model=ScenarioAdminResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("create_scenario", ["10 per minute"])[0])
async def create_scenario(
    request: Request,
    scenario_data: ScenarioCreateRequest,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> ScenarioAdminResponse:
    """Create a new user-local scenario."""
    created = await content.create_scenario(scenario_data, actor=ContentActor.for_user(user))
    logger.info("user_created_scenario", user_id=user.id, scenario_id=created.id)
    return created


@router.put("/scenarios/{scenario_id}", response_model=ScenarioAdminResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("update_scenario", ["10 per minute"])[0])
async def update_scenario(
    request: Request,
    scenario_id: int,
    scenario_data: ScenarioUpdateRequest,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> ScenarioAdminResponse:
    """Update one of the caller's local scenarios."""
    updated = await content.update_scenario(scenario_id, scenario_data, actor=ContentActor.for_user(user))
    logger.info("user_updated_scenario", user_id=user.id, scenario_id=scenario_id)
    return updated


@router.delete("/scenarios/{scenario_id}", response_model=DeleteScenarioResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("delete_scenario", ["10 per minute"])[0])
async def delete_scenario(
    request: Request,
    scenario_id: int,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> DeleteScenarioResponse:
    """Delete one of the caller's local scenarios."""
    await content.delete_scenario(scenario_id, actor=ContentActor.for_user(user))
    logger.info("user_deleted_scenario", user_id=user.id, scenario_id=scenario_id)
    return DeleteScenarioResponse(message="Scenario deleted successfully")


@router.post("/scenarios/{scenario_id}/copy", response_model=ScenarioAdminResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("create_scenario", ["10 per minute"])[0])
async def copy_scenario_to_local(
    request: Request,
    scenario_id: int,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> ScenarioAdminResponse:
    """Copy an accessible scenario to the caller's local scenarios."""
    copied = await content.copy_scenario(scenario_id, actor=ContentActor.for_user(user))
    logger.info("user_copied_scenario", user_id=user.id, original_id=scenario_id, new_id=copied.id)
    return copied


# ========== Agent Personality Endpoints ==========


@router.get("/agent-personalities", response_model=list[AgentPersonalityResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("get_all_agent_personalities", ["10 per minute"])[0])
async def list_my_agent_personalities(
    request: Request,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> list[AgentPersonalityResponse]:
    """List the caller's local agent personalities."""
    return await content.list_personalities(actor=ContentActor.for_user(user))


@router.post("/agent-personalities", response_model=AgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("create_agent_personality", ["10 per minute"])[0])
async def create_agent_personality(
    request: Request,
    personality_data: AgentPersonalityCreate,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> AgentPersonalityResponse:
    """Create a new user-local agent personality."""
    created = await content.create_personality(personality_data, actor=ContentActor.for_user(user))
    logger.info("user_created_agent_personality", user_id=user.id, personality_id=created.id)
    return created


@router.put("/agent-personalities/{personality_id}", response_model=AgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("update_agent_personality", ["10 per minute"])[0])
async def update_agent_personality(
    request: Request,
    personality_id: int,
    personality_data: AgentPersonalityUpdate,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> AgentPersonalityResponse:
    """Update one of the caller's local agent personalities."""
    updated = await content.update_personality(personality_id, personality_data, actor=ContentActor.for_user(user))
    logger.info("user_updated_agent_personality", user_id=user.id, personality_id=personality_id)
    return updated


@router.delete("/agent-personalities/{personality_id}", response_model=DeleteAgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("delete_agent_personality", ["10 per minute"])[0])
async def delete_agent_personality(
    request: Request,
    personality_id: int,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> DeleteAgentPersonalityResponse:
    """Delete one of the caller's local agent personalities."""
    await content.delete_personality(personality_id, actor=ContentActor.for_user(user))
    logger.info("user_deleted_agent_personality", user_id=user.id, personality_id=personality_id)
    return DeleteAgentPersonalityResponse(message="Agent personality deleted successfully")


@router.post("/agent-personalities/{personality_id}/copy", response_model=AgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("create_agent_personality", ["10 per minute"])[0])
async def copy_agent_personality_to_local(
    request: Request,
    personality_id: int,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> AgentPersonalityResponse:
    """Copy an accessible agent personality to the caller's local personalities."""
    copied = await content.copy_personality(personality_id, actor=ContentActor.for_user(user))
    logger.info("user_copied_agent_personality", user_id=user.id, original_id=personality_id, new_id=copied.id)
    return copied


# ========== Agent Endpoints ==========


@router.get("/agents", response_model=list[AgentResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("get_all_agents", ["10 per minute"])[0])
async def list_my_agents(
    request: Request,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> list[AgentResponse]:
    """List the caller's local agents."""
    return await content.list_agents(actor=ContentActor.for_user(user))


@router.post("/agents", response_model=AgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("create_agent", ["10 per minute"])[0])
async def create_agent(
    request: Request,
    agent_data: AgentCreate,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> AgentResponse:
    """Create a new user-local agent."""
    created = await content.create_agent(agent_data, actor=ContentActor.for_user(user))
    logger.info("user_created_agent", user_id=user.id, agent_id=created.id)
    return created


@router.put("/agents/{agent_id}", response_model=AgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("update_agent", ["10 per minute"])[0])
async def update_agent(
    request: Request,
    agent_id: str,
    agent_data: AgentUpdate,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> AgentResponse:
    """Update one of the caller's local agents."""
    updated = await content.update_agent(agent_id, agent_data, actor=ContentActor.for_user(user))
    logger.info("user_updated_agent", user_id=user.id, agent_id=agent_id)
    return updated


@router.delete("/agents/{agent_id}", response_model=DeleteAgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("delete_agent", ["10 per minute"])[0])
async def delete_agent(
    request: Request,
    agent_id: str,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> DeleteAgentResponse:
    """Delete one of the caller's local agents."""
    await content.delete_agent(agent_id, actor=ContentActor.for_user(user))
    logger.info("user_deleted_agent", user_id=user.id, agent_id=agent_id)
    return DeleteAgentResponse(message="Agent deleted successfully")


@router.post("/agents/{agent_id}/copy", response_model=AgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("create_agent", ["10 per minute"])[0])
async def copy_agent_to_local(
    request: Request,
    agent_id: str,
    target_scenario_id: int,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> AgentResponse:
    """Copy an accessible agent to the caller's local agents."""
    copied = await content.copy_agent(agent_id, target_scenario_id, actor=ContentActor.for_user(user))
    logger.info("user_copied_agent", user_id=user.id, original_id=agent_id, new_id=copied.id)
    return copied


# ========== Feedback Endpoints ==========


@router.get("/feedback", response_model=list[FeedbackResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("get_all_feedback", ["10 per minute"])[0])
async def list_my_feedback(
    request: Request,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> list[FeedbackResponse]:
    """List the caller's local feedback configurations."""
    return await content.list_feedback(actor=ContentActor.for_user(user))


@router.post("/feedback", response_model=FeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("create_feedback", ["10 per minute"])[0])
async def create_feedback(
    request: Request,
    feedback_data: FeedbackCreate,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> FeedbackResponse:
    """Create a new user-local feedback configuration."""
    created = await content.create_feedback(feedback_data, actor=ContentActor.for_user(user))
    logger.info("user_created_feedback", user_id=user.id, feedback_id=created.id)
    return created


@router.put("/feedback/{feedback_id}", response_model=FeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("update_feedback", ["10 per minute"])[0])
async def update_feedback(
    request: Request,
    feedback_id: int,
    feedback_data: FeedbackUpdate,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> FeedbackResponse:
    """Update one of the caller's local feedback configurations."""
    updated = await content.update_feedback(feedback_id, feedback_data, actor=ContentActor.for_user(user))
    logger.info("user_updated_feedback", user_id=user.id, feedback_id=feedback_id)
    return updated


@router.delete("/feedback/{feedback_id}", response_model=DeleteFeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("delete_feedback", ["10 per minute"])[0])
async def delete_feedback(
    request: Request,
    feedback_id: int,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> DeleteFeedbackResponse:
    """Delete one of the caller's local feedback configurations."""
    await content.delete_feedback(feedback_id, actor=ContentActor.for_user(user))
    logger.info("user_deleted_feedback", user_id=user.id, feedback_id=feedback_id)
    return DeleteFeedbackResponse(message="Feedback deleted successfully")


@router.post("/feedback/{feedback_id}/copy", response_model=FeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("create_feedback", ["10 per minute"])[0])
async def copy_feedback_to_local(
    request: Request,
    feedback_id: int,
    user: User = Depends(get_approved_user),
    content: ContentService = Depends(get_content_service),
) -> FeedbackResponse:
    """Copy an accessible feedback configuration to the caller's local feedback."""
    copied = await content.copy_feedback(feedback_id, actor=ContentActor.for_user(user))
    logger.info("user_copied_feedback", user_id=user.id, original_id=feedback_id, new_id=copied.id)
    return copied
