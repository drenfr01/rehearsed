"""Scenario API endpoints for handling scenario selection and management.

This module provides endpoints for scenario interactions, including getting
all scenarios available to a user (global + user-local).
"""

from fastapi import (
    APIRouter,
    Depends,
    Request,
)
from fastapi.security import HTTPAuthorizationCredentials

from app.api.v1.deps import (
    assert_scenario_access,
    bearer_security,
    get_current_user_from_any_token,
    get_optional_user,
    get_uow,
)
from app.core.config import settings
from app.core.limiter import limiter
from app.core.logging import logger
from app.models.user import User
from app.schemas.agent import AgentResponse
from app.schemas.scenario import (
    ScenarioRequest,
    ScenarioWithOwnerResponse,
)
from app.services.content_service import to_agent_response, to_scenario_with_owner_response
from app.services.database.uow import UnitOfWork
from app.utils.auth import TokenType, verify_token_any_type
from app.utils.sanitization import sanitize_string

router = APIRouter()


@router.get("/get-all", response_model=list[ScenarioWithOwnerResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_scenarios"][0])
async def get_all_scenarios(
    request: Request,
    user: User | None = Depends(get_optional_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[ScenarioWithOwnerResponse]:
    """Return all scenarios available to the caller (global + local when authenticated)."""
    logger.info("get_all_scenarios_request_received", user_id=user.id if user else None)
    if user and user.id is not None:
        scenarios = await uow.scenarios.get_scenarios_for_user(user.id)
    else:
        scenarios = await uow.scenarios.get_global_scenarios()
    return [to_scenario_with_owner_response(s) for s in scenarios]


@router.get("/get-by-id/{scenario_id}", response_model=ScenarioWithOwnerResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_scenario_by_id"][0])
async def get_scenario_by_id(
    request: Request,
    scenario_id: int,
    user: User | None = Depends(get_optional_user),
    uow: UnitOfWork = Depends(get_uow),
) -> ScenarioWithOwnerResponse:
    """Return a single scenario by ID after verifying access."""
    logger.info("get_scenario_by_id_request_received", scenario_id=scenario_id, user_id=user.id if user else None)
    scenario = await uow.scenarios.get_scenario(scenario_id)
    checked = assert_scenario_access(scenario, user.id if user else None)
    return to_scenario_with_owner_response(checked)


@router.post("/set-current-by-id", response_model=ScenarioWithOwnerResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["set_scenario_by_id"][0])
async def set_current_scenario_by_id(
    request: Request,
    scenario_request: ScenarioRequest,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_security),
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
) -> ScenarioWithOwnerResponse:
    """Persist the caller's selected scenario on their session (no global RAM state)."""
    logger.info(
        "set_current_scenario_by_id_request_received",
        scenario_id=scenario_request.scenario_id,
        user_id=user.id,
    )
    scenario = await uow.scenarios.get_scenario(scenario_request.scenario_id)
    checked = assert_scenario_access(scenario, user.id)
    result = verify_token_any_type(sanitize_string(credentials.credentials))
    if result is not None and result[1] == TokenType.SESSION and checked.id is not None:
        await uow.sessions.set_session_scenario(sanitize_string(result[0]), checked.id)
    return to_scenario_with_owner_response(checked)


@router.get("/{scenario_id}/agents", response_model=list[AgentResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("get_scenario_agents", ["30 per minute"])[0])
async def get_scenario_agents(
    request: Request,
    scenario_id: int,
    user: User | None = Depends(get_optional_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[AgentResponse]:
    """Get all agents for a specific scenario after verifying scenario access."""
    logger.info("get_scenario_agents_request_received", scenario_id=scenario_id, user_id=user.id if user else None)
    scenario = await uow.scenarios.get_scenario(scenario_id)
    assert_scenario_access(scenario, user.id if user else None)
    agents = await uow.agents.get_agents_by_scenario(scenario_id)
    return [to_agent_response(a, include_personality=True) for a in agents]
