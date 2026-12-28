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
from app.api.v1.deps import assert_scenario_access, get_database_service
from app.core.config import settings
from app.core.limiter import limiter
from app.core.logging import logger
from app.models.scenario import Scenario
from app.models.user import User
from app.schemas.agent import AgentPersonalityResponse, AgentResponse
from app.schemas.scenario import (
    ScenarioRequest,
    ScenarioWithOwnerResponse,
)
from app.services.database.base import DatabaseService

router = APIRouter()
security = HTTPBearer(auto_error=False)  # auto_error=False allows unauthenticated requests


def _to_scenario_response(scenario: Scenario) -> ScenarioWithOwnerResponse:
    """Map a Scenario ORM model to its API response DTO."""
    return ScenarioWithOwnerResponse(
        id=scenario.id,
        name=scenario.name,
        description=scenario.description,
        overview=scenario.overview,
        system_instructions=scenario.system_instructions,
        initial_prompt=scenario.initial_prompt,
        teaching_objectives=scenario.teaching_objectives or "",
        created_at=scenario.created_at,
        owner_id=scenario.owner_id,
        is_global=scenario.owner_id is None,
    )


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    database_service: DatabaseService = Depends(get_database_service),
) -> User | None:
    """Return the authenticated user when Bearer credentials are provided, or None if anonymous.

    Raises 401 when Bearer credentials are explicitly supplied but invalid or expired.
    """
    if credentials is None:
        return None
    return await get_current_user_from_any_token(credentials, database_service)


@router.get("/get-all", response_model=list[ScenarioWithOwnerResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_all_scenarios"][0])
async def get_all_scenarios(
    request: Request,
    user: User | None = Depends(get_optional_user),
    database_service: DatabaseService = Depends(get_database_service),
) -> list[ScenarioWithOwnerResponse]:
    """Return a list of all scenarios available to the user.

    If user is authenticated, returns global scenarios + user's local scenarios.
    If user is not authenticated, returns only global scenarios.
    """
    try:
        logger.info(
            "get_all_scenarios_request_received",
            user_id=user.id if user else None,
        )

        if user:
            scenarios = await database_service.scenarios.get_scenarios_for_user(user.id)
        else:
            scenarios = await database_service.scenarios.get_global_scenarios()

        return [_to_scenario_response(s) for s in scenarios]

    except Exception as e:
        logger.error("get_all_scenarios_request_failed", error=str(e), exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/get-by-id/{scenario_id}", response_model=ScenarioWithOwnerResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_scenario_by_id"][0])
async def get_scenario_by_id(
    request: Request,
    scenario_id: int,
    user: User | None = Depends(get_optional_user),
    database_service: DatabaseService = Depends(get_database_service),
) -> ScenarioWithOwnerResponse:
    """Return a scenario by its ID after verifying access."""
    try:
        logger.info(
            "get_scenario_by_id_request_received",
            scenario_id=scenario_id,
            user_id=user.id if user else None,
        )

        scenario = await database_service.scenarios.get_scenario(scenario_id)
        authorized = assert_scenario_access(scenario, user.id if user else None)
        return _to_scenario_response(authorized)

    except HTTPException:
        raise
    except Exception as e:
        logger.error("get_scenario_by_id_request_failed", error=str(e), exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/set-current-by-id", response_model=ScenarioWithOwnerResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["set_scenario_by_id"][0])
async def set_current_scenario_by_id(
    request: Request,
    scenario_request: ScenarioRequest,
    user: User = Depends(get_current_user_from_any_token),
    database_service: DatabaseService = Depends(get_database_service),
) -> ScenarioWithOwnerResponse:
    """Set the current scenario by its ID after verifying access."""
    try:
        logger.info(
            "set_current_scenario_by_id_request_received",
            scenario_id=scenario_request.scenario_id,
            user_id=user.id,
        )

        scenario = await database_service.scenarios.get_scenario(scenario_request.scenario_id)
        authorized = assert_scenario_access(scenario, user.id)
        database_service.scenarios.set_current_scenario(authorized)
        return _to_scenario_response(authorized)

    except HTTPException:
        raise
    except Exception as e:
        logger.error("set_current_scenario_by_id_request_failed", error=str(e), exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{scenario_id}/agents", response_model=list[AgentResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS.get("get_scenario_agents", ["30 per minute"])[0])
async def get_scenario_agents(
    request: Request,
    scenario_id: int,
    user: User | None = Depends(get_optional_user),
    database_service: DatabaseService = Depends(get_database_service),
) -> list[AgentResponse]:
    """Get all agents for a specific scenario.

    Args:
        request: The FastAPI request object for rate limiting.
        scenario_id: The ID of the scenario to get agents for.
        user: The optional authenticated user.
        database_service: The database service instance.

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
        scenario = await database_service.scenarios.get_scenario(scenario_id)
        assert_scenario_access(scenario, user.id if user else None)

        agents = await database_service.agents.get_agents_by_scenario(scenario_id)

        return [
            AgentResponse(
                id=a.id,
                name=a.name,
                scenario_id=a.scenario_id,
                agent_personality_id=a.agent_personality_id,
                agent_personality=AgentPersonalityResponse(
                    id=a.agent_personality.id,
                    name=a.agent_personality.name,
                    personality_description=a.agent_personality.personality_description,
                    created_at=a.agent_personality.created_at,
                    owner_id=a.agent_personality.owner_id,
                    is_global=a.agent_personality.owner_id is None,
                )
                if a.agent_personality
                else None,
                voice=a.voice.voice_name if a.voice else "",
                display_text_color=a.display_text_color,
                avatar_gcs_uri=a.avatar_gcs_uri or "",
                objective=a.objective,
                instructions=a.instructions,
                constraints=a.constraints,
                context=a.context,
                created_at=a.created_at,
                owner_id=a.owner_id,
                is_global=a.owner_id is None,
            )
            for a in agents
        ]

    except HTTPException:
        raise
    except Exception as e:
        logger.error("get_scenario_agents_failed", scenario_id=scenario_id, error=str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
