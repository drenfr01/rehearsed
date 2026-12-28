"""SimulationSession database repository (async)."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.models.simulation import (
    InlineFeedbackRecord,
    InlineFeedbackStatus,
    SimulationSession,
    WhiteboardState,
)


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

    async def list_runs_for_user(self, user_id: int) -> list[SimulationSession]:
        """List all simulation runs owned by ``user_id`` ordered newest first."""
        statement = (
            select(SimulationSession)
            .where(col(SimulationSession.user_id) == user_id)
            .order_by(desc(col(SimulationSession.created_at)))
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
        elements = list(initial_state.get("elements", [])) if isinstance(initial_state, dict) else []
        strokes = list(initial_state.get("freehand_strokes", [])) if isinstance(initial_state, dict) else []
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

    async def upsert_inline_feedback(
        self,
        session_id: str,
        turn_id: str,
        feedback_items: list[str],
        status: InlineFeedbackStatus = InlineFeedbackStatus.READY,
    ) -> InlineFeedbackRecord:
        """Create or update turn-keyed inline coaching feedback and flush."""
        existing = await self.get_inline_feedback(session_id, turn_id)
        if existing is not None:
            existing.feedback_items = list(feedback_items)
            existing.status = status
            self._session.add(existing)
            await self._session.flush()
            await self._session.refresh(existing)
            return existing

        record = InlineFeedbackRecord(
            session_id=session_id,
            turn_id=turn_id,
            feedback_items=list(feedback_items),
            status=status,
        )
        self._session.add(record)
        await self._session.flush()
        await self._session.refresh(record)
        return record

    async def get_inline_feedback(
        self,
        session_id: str,
        turn_id: str,
    ) -> InlineFeedbackRecord | None:
        """Fetch inline feedback for a single ``(session_id, turn_id)`` pair."""
        statement = select(InlineFeedbackRecord).where(
            col(InlineFeedbackRecord.session_id) == session_id,
            col(InlineFeedbackRecord.turn_id) == turn_id,
        )
        result = await self._session.execute(statement)
        return result.scalars().first()

    async def list_inline_feedback(self, session_id: str) -> list[InlineFeedbackRecord]:
        """List all persisted inline feedback records for ``session_id``."""
        statement = (
            select(InlineFeedbackRecord)
            .where(col(InlineFeedbackRecord.session_id) == session_id)
            .order_by(col(InlineFeedbackRecord.id))
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())
