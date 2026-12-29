"""Scenario API endpoints for handling scenario selection and management.

This module provides endpoints for scenario interactions, including getting
all scenarios available to a user (global + user-local).
"""

from fastapi import (
    APIRouter,
    Depends,
    Request,
)

from app.api.v1.deps import (
    AuthContext,
    assert_scenario_access,
    get_current_auth_context,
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
    auth: AuthContext = Depends(get_current_auth_context),
    uow: UnitOfWork = Depends(get_uow),
) -> ScenarioWithOwnerResponse:
    """Validate scenario access and persist the selection on the active session when using a session token.

    User-type tokens have no auth session row, so they validate access and return the scenario without persisting.
    """
    logger.info(
        "set_current_scenario_by_id_request_received",
        scenario_id=scenario_request.scenario_id,
        user_id=auth.user.id,
        has_session=auth.session_id is not None,
    )
    scenario = await uow.scenarios.get_scenario(scenario_request.scenario_id)
    checked = assert_scenario_access(scenario, auth.user.id)
    if auth.session_id is not None and checked.id is not None:
        await uow.sessions.set_session_scenario(auth.session_id, checked.id)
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
