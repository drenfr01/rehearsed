"""SimulationSession database repository (async)."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.simulation import SimulationSession, WhiteboardState


class SimulationSessionRepository:
    """Async repository for practice run records and initial whiteboard state."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session

    async def create_run(self, run: SimulationSession) -> SimulationSession:
        """Persist a new SimulationSession record and flush."""
        self._session.add(run)
        await self._session.flush()
        await self._session.refresh(run)
        logger.info(
            "simulation_session_created",
            run_id=run.id,
            user_id=run.user_id,
            scenario_id=run.scenario_id,
            mode=str(run.mode),
            orchestrator_backend=str(run.orchestrator_backend),
        )
        return run

    async def get_run(self, run_id: str) -> SimulationSession | None:
        """Fetch a simulation run by its UUID."""
        return await self._session.get(SimulationSession, run_id)

    async def list_runs_for_user(
        self,
        user_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[SimulationSession]:
        """List simulation runs owned by ``user_id`` ordered newest first with pagination."""
        statement = (
            select(SimulationSession)
            .where(col(SimulationSession.user_id) == user_id)
            .order_by(desc(col(SimulationSession.created_at)))
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def delete_run(self, run: SimulationSession) -> None:
        """Delete a simulation run (cascades dependent run tables)."""
        run_id = run.id
        await self._session.delete(run)
        await self._session.flush()
        logger.info("simulation_session_deleted", run_id=run_id)

    async def init_whiteboard_state(
        self,
        session_id: str,
        initial_state: dict[str, Any] | None = None,
    ) -> WhiteboardState:
        """Initialize authoritative whiteboard state row for a simulation run."""
        raw_elements = initial_state.get("elements") if isinstance(initial_state, dict) else None
        raw_strokes = initial_state.get("freehand_strokes") if isinstance(initial_state, dict) else None
        elements = list(raw_elements) if isinstance(raw_elements, list) else []
        strokes = list(raw_strokes) if isinstance(raw_strokes, list) else []
        state = WhiteboardState(
            session_id=session_id,
            board_version=0,
            elements=elements,
            freehand_strokes=strokes,
            updated_at=datetime.now(UTC),
        )
        self._session.add(state)
        await self._session.flush()
        await self._session.refresh(state)
        return state
