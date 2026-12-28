"""Admin endpoints for user and global content management."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.v1.deps import get_uow, unauthorized_exception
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
    DeleteAgentPersonalityResponse,
    DeleteAgentResponse,
)
from app.schemas.auth import DeleteUserResponse, UserCreate, UserResponse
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
from app.services.content_service import ContentService
from app.services.database.uow import UnitOfWork
from app.utils.auth import TokenType, create_access_token, verify_token
from app.utils.sanitization import sanitize_email, sanitize_string, validate_password_strength

router = APIRouter()
security = HTTPBearer()


def _to_user_response(user: User, *, include_token: bool = False) -> UserResponse:
    """Map a User ORM model to UserResponse."""
    assert user.id is not None  # noqa: S101
    token = create_access_token(str(user.id), token_type=TokenType.USER) if include_token else None
    return UserResponse(
        id=user.id,
        email=user.email,
        is_admin=user.is_admin,
        is_approved=user.is_approved,
        created_at=user.created_at,
        token=token,
    )


async def get_current_admin_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    uow: UnitOfWork = Depends(get_uow),
) -> User:
    """Resolve the current admin user from a session token."""
    try:
        token = sanitize_string(credentials.credentials)
        session_id = verify_token(token, expected_type="session")
        if session_id is None:
            logger.error("invalid_token", token_part=token[:10] + "...")
            raise unauthorized_exception()
        session_id = sanitize_string(session_id)
    except ValueError as ve:
        logger.error("token_validation_failed", error=str(ve), exc_info=True)
        raise unauthorized_exception()

    session = await uow.sessions.get_session(session_id)
    if session is None:
        raise unauthorized_exception()

    user = await uow.users.get_user(session.user_id)
    if user is None:
        raise unauthorized_exception()

    if not user.is_admin:
        logger.warning("unauthorized_admin_access_attempt", user_id=user.id)
        raise HTTPException(status_code=403, detail="Admin access required")

    return user


# ========== User Management Endpoints ==========


@router.get("/users", response_model=list[UserResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_users"][0])
async def list_users(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[UserResponse]:
    """List all users in the system."""
    users = await uow.users.get_all_users()
    return [_to_user_response(u) for u in users]


@router.get("/users/pending", response_model=list[UserResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_pending_users"][0])
async def list_pending_users(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[UserResponse]:
    """List all users pending admin approval."""
    users = await uow.users.get_pending_users()
    return [_to_user_response(u) for u in users]


@router.get("/users/{user_id}", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_user_by_id"][0])
async def get_user(
    request: Request,
    user_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> UserResponse:
    """Get a specific user by ID."""
    user = await uow.users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return _to_user_response(user)


@router.post("/users", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_user"][0])
async def create_user(
    request: Request,
    user_data: UserCreate,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> UserResponse:
    """Create a new automatically approved user (admin only)."""
    try:
        sanitized_email = sanitize_email(user_data.email)
        password = user_data.password.get_secret_value()
        validate_password_strength(password)
    except ValueError as ve:
        raise HTTPException(status_code=422, detail=str(ve))

    if await uow.users.get_user_by_email(sanitized_email):
        raise HTTPException(status_code=400, detail="Email already registered")

    user = await uow.users.create_user(
        email=sanitized_email,
        password=User.hash_password(password),
        is_approved=True,
    )
    logger.info("admin_created_user", admin_id=admin_user.id, new_user_id=user.id)
    return _to_user_response(user, include_token=True)


@router.put("/users/{user_id}", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["update_user"][0])
async def update_user(
    request: Request,
    user_id: int,
    email: str | None = None,
    is_admin: bool | None = None,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> UserResponse:
    """Update a user's email or admin status (admin only)."""
    user = await uow.users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user_id == admin_user.id and is_admin is False:
        raise HTTPException(status_code=400, detail="Cannot remove admin status from yourself")

    updated = False
    if email is not None and email != user.email:
        try:
            sanitized_email = sanitize_email(email)
        except ValueError as ve:
            raise HTTPException(status_code=422, detail=str(ve))
        existing_user = await uow.users.get_user_by_email(sanitized_email)
        if existing_user and existing_user.id != user_id:
            raise HTTPException(status_code=400, detail="Email already in use")
        user = await uow.users.update_user_email(user_id, sanitized_email)
        updated = True

    if is_admin is not None and is_admin != user.is_admin:
        user = await uow.users.update_user_admin_status(user_id, is_admin)
        updated = True

    if updated:
        logger.info("admin_updated_user", admin_id=admin_user.id, updated_user_id=user_id)
    return _to_user_response(user)


@router.post("/users/{user_id}/approve", response_model=UserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["approve_user"][0])
async def approve_user(
    request: Request,
    user_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> UserResponse:
    """Approve a pending user account (admin only)."""
    user = await uow.users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.is_approved:
        raise HTTPException(status_code=400, detail="User is already approved")

    approved = await uow.users.approve_user(user_id)
    logger.info("admin_approved_user", admin_id=admin_user.id, approved_user_id=user_id)
    return _to_user_response(approved)


@router.post("/users/{user_id}/reject", response_model=DeleteUserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["reject_user"][0])
async def reject_user(
    request: Request,
    user_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> DeleteUserResponse:
    """Reject and delete a pending user account (admin only)."""
    user = await uow.users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.is_approved:
        raise HTTPException(status_code=400, detail="Cannot reject an already approved user. Use delete instead.")

    await uow.users.delete_user(user_id)
    logger.info("admin_rejected_user", admin_id=admin_user.id, rejected_user_id=user_id)
    return DeleteUserResponse(message="User rejected and deleted")


@router.delete("/users/{user_id}", response_model=DeleteUserResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_user"][0])
async def delete_user(
    request: Request,
    user_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> DeleteUserResponse:
    """Delete a user and all of their sessions atomically (admin only)."""
    if user_id == admin_user.id:
        raise HTTPException(status_code=400, detail="Cannot delete your own account")

    user = await uow.users.get_user(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    user_sessions = await uow.sessions.get_user_sessions(user_id)
    for session in user_sessions:
        await uow.sessions.delete_session(session.id)

    await uow.users.delete_user(user_id)
    logger.info(
        "admin_deleted_user",
        admin_id=admin_user.id,
        deleted_user_id=user_id,
        sessions_deleted=len(user_sessions),
    )
    return DeleteUserResponse(message="User deleted successfully")


# ========== AgentPersonality Endpoints ==========


@router.get("/agent-personalities", response_model=list[AgentPersonalityResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_agent_personalities"][0])
async def list_agent_personalities(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[AgentPersonalityResponse]:
    """List all agent personalities."""
    return await ContentService(uow).list_personalities(owner_id=None)


@router.get("/agent-personalities/{personality_id}", response_model=AgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_agent_personality_by_id"][0])
async def get_agent_personality(
    request: Request,
    personality_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> AgentPersonalityResponse:
    """Get a specific agent personality by ID."""
    return await ContentService(uow).get_personality(personality_id)


@router.post("/agent-personalities", response_model=AgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_agent_personality"][0])
async def create_agent_personality(
    request: Request,
    personality_data: AgentPersonalityCreate,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> AgentPersonalityResponse:
    """Create a new global agent personality."""
    created = await ContentService(uow).create_personality(personality_data, owner_id=None)
    logger.info("admin_created_agent_personality", admin_id=admin_user.id, personality_id=created.id)
    return created


@router.put("/agent-personalities/{personality_id}", response_model=AgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["update_agent_personality"][0])
async def update_agent_personality(
    request: Request,
    personality_id: int,
    personality_data: AgentPersonalityUpdate,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> AgentPersonalityResponse:
    """Update an agent personality."""
    updated = await ContentService(uow).update_personality(personality_id, personality_data, owner_id=None)
    logger.info("admin_updated_agent_personality", admin_id=admin_user.id, personality_id=personality_id)
    return updated


@router.delete("/agent-personalities/{personality_id}", response_model=DeleteAgentPersonalityResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_agent_personality"][0])
async def delete_agent_personality(
    request: Request,
    personality_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> DeleteAgentPersonalityResponse:
    """Delete an agent personality."""
    await ContentService(uow).delete_personality(personality_id, owner_id=None)
    logger.info("admin_deleted_agent_personality", admin_id=admin_user.id, personality_id=personality_id)
    return DeleteAgentPersonalityResponse(message="Agent personality deleted successfully")


# ========== Agent Endpoints ==========


@router.get("/agents", response_model=list[AgentResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_agents"][0])
async def list_agents(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[AgentResponse]:
    """List all agents."""
    return await ContentService(uow).list_agents(owner_id=None)


@router.get("/agents/{agent_id}", response_model=AgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_agent_by_id"][0])
async def get_agent(
    request: Request,
    agent_id: str,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> AgentResponse:
    """Get a specific agent by ID."""
    return await ContentService(uow).get_agent(agent_id)


@router.post("/agents", response_model=AgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_agent"][0])
async def create_agent(
    request: Request,
    agent_data: AgentCreate,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> AgentResponse:
    """Create a new global agent."""
    created = await ContentService(uow).create_agent(agent_data, owner_id=None)
    logger.info("admin_created_agent", admin_id=admin_user.id, agent_id=created.id, scenario_id=created.scenario_id)
    return created


@router.put("/agents/{agent_id}", response_model=AgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["update_agent"][0])
async def update_agent(
    request: Request,
    agent_id: str,
    agent_data: AgentUpdate,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> AgentResponse:
    """Update an agent."""
    updated = await ContentService(uow).update_agent(agent_id, agent_data, owner_id=None)
    logger.info("admin_updated_agent", admin_id=admin_user.id, agent_id=agent_id, scenario_id=updated.scenario_id)
    return updated


@router.delete("/agents/{agent_id}", response_model=DeleteAgentResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_agent"][0])
async def delete_agent(
    request: Request,
    agent_id: str,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> DeleteAgentResponse:
    """Delete an agent."""
    await ContentService(uow).delete_agent(agent_id, owner_id=None)
    logger.info("admin_deleted_agent", admin_id=admin_user.id, agent_id=agent_id)
    return DeleteAgentResponse(message="Agent deleted successfully")


# ========== Scenario Endpoints ==========


@router.get("/scenarios", response_model=list[ScenarioAdminResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_scenarios"][0])
async def list_scenarios(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[ScenarioAdminResponse]:
    """List all scenarios."""
    return await ContentService(uow).list_scenarios(owner_id=None)


@router.get("/scenarios/{scenario_id}", response_model=ScenarioAdminResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_scenario_by_id"][0])
async def get_scenario(
    request: Request,
    scenario_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> ScenarioAdminResponse:
    """Get a specific scenario by ID."""
    return await ContentService(uow).get_scenario(scenario_id)


@router.post("/scenarios", response_model=ScenarioAdminResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_scenario"][0])
async def create_scenario(
    request: Request,
    scenario_data: ScenarioCreateRequest,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> ScenarioAdminResponse:
    """Create a new global scenario."""
    created = await ContentService(uow).create_scenario(scenario_data, owner_id=None)
    logger.info("admin_created_scenario", admin_id=admin_user.id, scenario_id=created.id)
    return created


@router.put("/scenarios/{scenario_id}", response_model=ScenarioAdminResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["update_scenario"][0])
async def update_scenario(
    request: Request,
    scenario_id: int,
    scenario_data: ScenarioUpdateRequest,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> ScenarioAdminResponse:
    """Update a scenario."""
    updated = await ContentService(uow).update_scenario(scenario_id, scenario_data, owner_id=None)
    logger.info("admin_updated_scenario", admin_id=admin_user.id, scenario_id=scenario_id)
    return updated


@router.delete("/scenarios/{scenario_id}", response_model=DeleteScenarioResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_scenario"][0])
async def delete_scenario(
    request: Request,
    scenario_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> DeleteScenarioResponse:
    """Delete a scenario."""
    await ContentService(uow).delete_scenario(scenario_id, owner_id=None)
    logger.info("admin_deleted_scenario", admin_id=admin_user.id, scenario_id=scenario_id)
    return DeleteScenarioResponse(message="Scenario deleted successfully")


# ========== Feedback Endpoints ==========


@router.get("/feedback", response_model=list[FeedbackResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_feedback"][0])
async def list_feedback(
    request: Request,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[FeedbackResponse]:
    """List all feedback configurations."""
    return await ContentService(uow).list_feedback(owner_id=None)


@router.get("/feedback/{feedback_id}", response_model=FeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_feedback_by_id"][0])
async def get_feedback(
    request: Request,
    feedback_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> FeedbackResponse:
    """Get a specific feedback configuration by ID."""
    return await ContentService(uow).get_feedback(feedback_id)


@router.post("/feedback", response_model=FeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_feedback"][0])
async def create_feedback(
    request: Request,
    feedback_data: FeedbackCreate,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> FeedbackResponse:
    """Create a new global feedback configuration."""
    created = await ContentService(uow).create_feedback(feedback_data, owner_id=None)
    logger.info("admin_created_feedback", admin_id=admin_user.id, feedback_id=created.id)
    return created


@router.put("/feedback/{feedback_id}", response_model=FeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["update_feedback"][0])
async def update_feedback(
    request: Request,
    feedback_id: int,
    feedback_data: FeedbackUpdate,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> FeedbackResponse:
    """Update a feedback configuration."""
    updated = await ContentService(uow).update_feedback(feedback_id, feedback_data, owner_id=None)
    logger.info("admin_updated_feedback", admin_id=admin_user.id, feedback_id=feedback_id)
    return updated


@router.delete("/feedback/{feedback_id}", response_model=DeleteFeedbackResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_feedback"][0])
async def delete_feedback(
    request: Request,
    feedback_id: int,
    admin_user: User = Depends(get_current_admin_user),
    uow: UnitOfWork = Depends(get_uow),
) -> DeleteFeedbackResponse:
    """Delete a feedback configuration."""
    await ContentService(uow).delete_feedback(feedback_id, owner_id=None)
    logger.info("admin_deleted_feedback", admin_id=admin_user.id, feedback_id=feedback_id)
    return DeleteFeedbackResponse(message="Feedback deleted successfully")
