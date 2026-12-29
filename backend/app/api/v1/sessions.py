"""Simulation practice run API endpoints decoupled from login auth sessions."""

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.v1.deps import get_current_user_from_any_token, get_simulation_session_service
from app.core.config import settings
from app.core.limiter import limiter
from app.models.user import User
from app.schemas.simulation import (
    DeleteSimulationSessionResponse,
    SimulationSessionCreateRequest,
    SimulationSessionResponse,
    SimulationSessionSummaryResponse,
)
from app.services.simulation_session_service import SimulationSessionService

router = APIRouter()


@router.post("", response_model=SimulationSessionResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["create_simulation_session"][0])
async def create_simulation_session(
    request: Request,
    body: SimulationSessionCreateRequest,
    user: User = Depends(get_current_user_from_any_token),
    service: SimulationSessionService = Depends(get_simulation_session_service),
) -> SimulationSessionResponse:
    """Create a new simulation run with frozen scenario and LLM configuration snapshots."""
    return await service.create_run(body, user)


@router.get("", response_model=list[SimulationSessionSummaryResponse])
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["list_simulation_sessions"][0])
async def list_simulation_sessions(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200, description="Maximum number of runs to return"),
    offset: int = Query(default=0, ge=0, description="Number of runs to skip"),
    user: User = Depends(get_current_user_from_any_token),
    service: SimulationSessionService = Depends(get_simulation_session_service),
) -> list[SimulationSessionSummaryResponse]:
    """List paginated summaries of simulation runs owned by the authenticated user."""
    return await service.list_runs(user, limit=limit, offset=offset)


@router.get("/{run_id}", response_model=SimulationSessionResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["get_simulation_session"][0])
async def get_simulation_session(
    request: Request,
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    service: SimulationSessionService = Depends(get_simulation_session_service),
) -> SimulationSessionResponse:
    """Fetch a single simulation run owned by the authenticated user."""
    return await service.get_run(run_id, user)


@router.delete("/{run_id}", response_model=DeleteSimulationSessionResponse)
@limiter.limit(settings.RATE_LIMIT_ENDPOINTS["delete_simulation_session"][0])
async def delete_simulation_session(
    request: Request,
    run_id: str,
    user: User = Depends(get_current_user_from_any_token),
    service: SimulationSessionService = Depends(get_simulation_session_service),
) -> DeleteSimulationSessionResponse:
    """Delete a simulation run owned by the authenticated user (cascades child records)."""
    return await service.delete_run(run_id, user)
