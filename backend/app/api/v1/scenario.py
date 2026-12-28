"""Scenario API endpoints for handling scenario selection and management.

This module provides endpoints for scenario interactions, including getting
all scenarios available to a user (global + user-local).
"""

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
)
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
)

from app.api.v1.auth import get_current_user_from_any_token
from app.api.v1.deps import assert_scenario_access, get_uow
from app.core.config import settings
from app.core.limiter import limiter
from app.core.logging import logger
from app.models.scenario import Scenario
from app.models.user import User
from app.schemas.agent import AgentResponse
from app.schemas.scenario import (
    ScenarioRequest,
    ScenarioWithOwnerResponse,
)
from app.services.content_service import to_agent_response
from app.services.database.uow import UnitOfWork
from app.utils.auth import TokenType, verify_token_any_type
from app.utils.sanitization import sanitize_string

router = APIRouter()
security = HTTPBearer(auto_error=False)  # auto_error=False allows unauthenticated requests


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    uow: UnitOfWork = Depends(get_uow),
) -> User | None:
    """Get the current user from the token if provided, otherwise return None.

    Args:
        credentials: The optional HTTP authorization credentials.
        uow: The request-scoped Unit of Work.

    Returns:
        Optional[User]: The authenticated user if token is valid, None otherwise.
    """
    if credentials is None:
        return None

    try:
        token = sanitize_string(credentials.credentials)
        result = verify_token_any_type(token)

        if result is None:
            return None

        subject, token_type = result

        if token_type == TokenType.SESSION:
            subject = sanitize_string(subject)
            session = await uow.sessions.get_session(subject)
            if session is None:
                return None
            return await uow.users.get_user(session.user_id)
        elif token_type == TokenType.USER:
            try:
                user_id = int(subject)
                return await uow.users.get_user(user_id)
            except (ValueError, TypeError):
                return None
        return None
    except Exception:
        return None


@router.get("/get-all", response_model=list[ScenarioWithOwnerResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_scenarios"][0])
async def get_all_scenarios(
    request: Request,
    user: User | None = Depends(get_optional_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[ScenarioWithOwnerResponse]:
    """Return a list of all scenarios available to the user.

    If user is authenticated, returns global scenarios + user's local scenarios.
    If user is not authenticated, returns only global scenarios.

    Args:
        request: The FastAPI request object for rate limiting.
        user: The optional authenticated user.
        uow: The request-scoped Unit of Work.

    Returns:
        List[ScenarioWithOwnerResponse]: A list of scenarios with ownership info.

    Raises:
        HTTPException: If there's an error processing the request.
    """
    try:
        logger.info(
            "get_all_scenarios_request_received",
            user_id=user.id if user else None,
        )

        if user:
            # Return global + user's local scenarios
            scenarios = await uow.scenarios.get_scenarios_for_user(user.id)
        else:
            # Return only global scenarios
            scenarios = await uow.scenarios.get_global_scenarios()

        return [
            ScenarioWithOwnerResponse(
                id=s.id,
                name=s.name,
                description=s.description,
                overview=s.overview,
                system_instructions=s.system_instructions,
                initial_prompt=s.initial_prompt,
                teaching_objectives=s.teaching_objectives or "",
                created_at=s.created_at,
                owner_id=s.owner_id,
                is_global=s.owner_id is None,
            )
            for s in scenarios
        ]

    except Exception as e:
        logger.error("get_all_scenarios_request_failed", error=str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/get-by-id/{scenario_id}", response_model=Scenario)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_scenario_by_id"][0])
async def get_scenario_by_id(
    request: Request,
    scenario_id: int,
    user: User | None = Depends(get_optional_user),
    uow: UnitOfWork = Depends(get_uow),
) -> Scenario:
    """Return a scenario by its ID.

    Args:
        request: The FastAPI request object for rate limiting.
        scenario_id: The ID of the scenario to get.
        user: The optional authenticated user.
        uow: The request-scoped Unit of Work.

    Returns:
        Scenario: The scenario with the given ID.

    Raises:
        HTTPException: If the scenario is not found, access is denied, or an error occurs.
    """
    try:
        logger.info(
            "get_scenario_by_id_request_received",
            scenario_id=scenario_id,
            user_id=user.id if user else None,
        )

        scenario = await uow.scenarios.get_scenario(scenario_id)
        return assert_scenario_access(scenario, user.id if user else None)

    except HTTPException:
        raise
    except Exception as e:
        logger.error("get_scenario_by_id_request_failed", error=str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/set-current-by-id", response_model=Scenario)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["set_scenario_by_id"][0])
async def set_current_scenario_by_id(
    request: Request,
    scenario_request: ScenarioRequest,
    user: User = Depends(get_current_user_from_any_token),
    uow: UnitOfWork = Depends(get_uow),
) -> Scenario:
    """Set the current scenario by its ID after verifying access.

    Args:
        request: The FastAPI request object for rate limiting.
        scenario_request: The request object containing the scenario ID.
        user: The authenticated user.
        uow: The request-scoped Unit of Work.

    Returns:
        Scenario: The scenario that was set.

    Raises:
        HTTPException: If the scenario is not found, access is denied, or an error occurs.
    """
    try:
        logger.info(
            "set_current_scenario_by_id_request_received",
            scenario_id=scenario_request.scenario_id,
            user_id=user.id,
        )

        scenario = await uow.scenarios.get_scenario(scenario_request.scenario_id)
        assert_scenario_access(scenario, user.id)
        return await uow.scenarios.set_scenario(scenario_request.scenario_id)

    except HTTPException:
        raise
    except Exception as e:
        logger.error("set_current_scenario_by_id_request_failed", error=str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{scenario_id}/agents", response_model=list[AgentResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("get_scenario_agents", ["30 per minute"])[0])
async def get_scenario_agents(
    request: Request,
    scenario_id: int,
    user: User | None = Depends(get_optional_user),
    uow: UnitOfWork = Depends(get_uow),
) -> list[AgentResponse]:
    """Get all agents for a specific scenario.

    Args:
        request: The FastAPI request object for rate limiting.
        scenario_id: The ID of the scenario to get agents for.
        user: The optional authenticated user.
        uow: The request-scoped Unit of Work.

    Returns:
        List[AgentResponse]: A list of agents belonging to the scenario.

    Raises:
        HTTPException: If the scenario is not found or user doesn't have access.
    """
    try:
        logger.info(
            "get_scenario_agents_request_received",
            scenario_id=scenario_id,
            user_id=user.id if user else None,
        )

        # Verify scenario exists and caller has access
        scenario = await uow.scenarios.get_scenario(scenario_id)
        assert_scenario_access(scenario, user.id if user else None)

        agents = await uow.agents.get_agents_by_scenario(scenario_id)

        return [to_agent_response(a, include_personality=True) for a in agents]

    except HTTPException:
        raise
    except Exception as e:
        logger.error("get_scenario_agents_failed", scenario_id=scenario_id, error=str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
