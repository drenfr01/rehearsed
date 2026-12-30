"""SimulationSession database repository (async)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, desc, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from app.core.logging import logger
from app.core.whiteboard.engine import apply_board_ops, simplify_freehand_strokes
from app.core.whiteboard.schemas import WhiteboardAction
from app.models.simulation import (
    InlineFeedbackRecord,
    InlineFeedbackStatus,
    SimulationSession,
    TurnIdempotency,
    TurnStatus,
    WhiteboardActor,
    WhiteboardHistory,
    WhiteboardState,
)

# Dedicated Postgres advisory lock namespace preventing collisions with other features.
_TURN_LEASE_LOCK_NAMESPACE = 740_101


@dataclass(frozen=True, slots=True)
class TeacherBoardUpdate:
    """Bundled teacher whiteboard mutation committed in Tx 2 after Model Armor clears."""

    turn_id: str
    base_version: int
    board_diff: list[WhiteboardAction]
    freehand_strokes: list[dict[str, Any]] | None
    focused_element_id: str | None
    artifact_key: str | None = None


@dataclass(frozen=True, slots=True)
class StudentBoardUpdate:
    """Bundled validated student whiteboard mutation committed alongside the teacher delta."""

    turn_id: str
    student_id: str
    actions: list[WhiteboardAction]
    focused_element_id: str | None = None
    fallback_triggered: bool = False


@dataclass(frozen=True, slots=True)
class BoardCommitResult:
    """Outcome of an atomic optimistic-concurrency whiteboard commit."""

    conflict: bool
    state: WhiteboardState


class TurnLeaseState(StrEnum):
    """Outcome of attempting to acquire an idempotent turn lease."""

    ACQUIRED = "acquired"
    REPLAY = "replay"
    IN_PROGRESS = "in_progress"


@dataclass(frozen=True, slots=True)
class TurnLeaseResult:
    """Result returned by ``SimulationSessionRepository.acquire_turn_lease``."""

    state: TurnLeaseState
    record: TurnIdempotency
    replay_payload: dict[str, Any] | None = None
    lease_expires_at: datetime | None = None


def _ensure_utc(value: datetime | None) -> datetime | None:
    """Normalize naive datetimes (returned by SQLite) to timezone-aware UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _extract_turn_tokens(payload: dict[str, Any] | None) -> int:
    """Extract prompt + completion token counts from a completed turn replay payload."""
    if not isinstance(payload, dict):
        return 0
    student_response = payload.get("student_response")
    if not isinstance(student_response, dict):
        return 0
    telemetry = student_response.get("telemetry")
    if not isinstance(telemetry, dict):
        return 0
    prompt_tokens = int(telemetry.get("prompt_tokens", 0) or 0)
    completion_tokens = int(telemetry.get("completion_tokens", 0) or 0)
    return prompt_tokens + completion_tokens


class SimulationSessionRepository:
    """Async repository for practice run records and initial whiteboard state."""

    def __init__(self, session: AsyncSession) -> None:
        """Initialize repository with a request-scoped AsyncSession."""
        self._session = session

    async def lock_session(self, session_id: str) -> None:
        """Acquire the namespaced per-session Postgres transaction advisory lock."""
        await self._lock_session_turn(session_id)

    async def _lock_session_turn(self, session_id: str) -> None:
        """Acquire a namespaced Postgres advisory lock for ``session_id``."""
        bind = self._session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            await self._session.execute(
                text("SELECT pg_advisory_xact_lock(:ns, hashtext(:sid))"),
                {"ns": _TURN_LEASE_LOCK_NAMESPACE, "sid": session_id},
            )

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

    async def upsert_inline_feedback(
        self,
        session_id: str,
        turn_id: str,
        feedback_items: list[str],
        status: InlineFeedbackStatus = InlineFeedbackStatus.READY,
    ) -> InlineFeedbackRecord:
        """Atomically create or update turn-keyed inline coaching feedback and flush."""
        bind = self._session.get_bind()
        dialect_name = bind.dialect.name if bind is not None else "postgresql"
        insert_fn = sqlite_insert if dialect_name == "sqlite" else pg_insert
        stmt = (
            insert_fn(InlineFeedbackRecord)
            .values(
                session_id=session_id,
                turn_id=turn_id,
                feedback_items=list(feedback_items),
                status=status,
            )
            .on_conflict_do_update(
                index_elements=["session_id", "turn_id"],
                set_={"feedback_items": list(feedback_items), "status": status},
            )
        )
        await self._session.execute(stmt)
        await self._session.flush()
        record = await self.get_inline_feedback(session_id, turn_id)
        if record is None:
            raise RuntimeError(f"Inline feedback row missing after upsert for ({session_id}, {turn_id})")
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

    async def delete_inline_feedback(self, session_id: str) -> None:
        """Delete all persisted inline feedback rows for ``session_id``."""
        statement = delete(InlineFeedbackRecord).where(col(InlineFeedbackRecord.session_id) == session_id)
        await self._session.execute(statement)
        await self._session.flush()

    async def get_whiteboard_version(self, session_id: str) -> int:
        """Return the committed ``board_version`` for ``session_id``, or ``0`` if absent."""
        state = await self._session.get(WhiteboardState, session_id)
        return state.board_version if state is not None else 0

    async def get_whiteboard_state(self, session_id: str) -> WhiteboardState | None:
        """Return the authoritative ``WhiteboardState`` row for ``session_id``."""
        return await self._session.get(WhiteboardState, session_id)

    async def get_or_init_whiteboard_state(
        self,
        session_id: str,
        initial_state: dict[str, Any] | None = None,
    ) -> WhiteboardState:
        """Fetch existing ``WhiteboardState`` or initialize version 0 lazily."""
        state = await self._session.get(WhiteboardState, session_id)
        if state is not None:
            return state
        return await self.init_whiteboard_state(session_id, initial_state)

    async def list_whiteboard_history(self, session_id: str) -> list[WhiteboardHistory]:
        """Return ordered append-only whiteboard history records for ``session_id``."""
        statement = (
            select(WhiteboardHistory)
            .where(col(WhiteboardHistory.session_id) == session_id)
            .order_by(col(WhiteboardHistory.id))
        )
        result = await self._session.execute(statement)
        return list(result.scalars().all())

    async def find_artifact_key_for_turn(self, session_id: str, turn_id: str) -> str | None:
        """Look up the latest canonical snapshot filename recorded for ``(session_id, turn_id)``."""
        statement = (
            select(WhiteboardHistory.artifact_key)
            .where(
                col(WhiteboardHistory.session_id) == session_id,
                col(WhiteboardHistory.turn_id) == turn_id,
                col(WhiteboardHistory.artifact_key).is_not(None),
            )
            .order_by(desc(col(WhiteboardHistory.id)))
            .limit(1)
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none()

    def _encode_history_ops(
        self,
        actions: Sequence[WhiteboardAction],
        *,
        focused_element_id: str | None,
        fallback_triggered: bool = False,
    ) -> list[dict[str, Any]]:
        """Serialize action dicts plus optional turn metadata without altering table schema."""
        encoded = [action.model_dump(mode="json", exclude_none=True) for action in actions]
        if focused_element_id or fallback_triggered:
            encoded.append(
                {
                    "_meta": {
                        "focused_element_id": focused_element_id,
                        "fallback_triggered": fallback_triggered,
                    }
                }
            )
        return encoded

    def _apply_teacher_update(
        self,
        session_id: str,
        state: WhiteboardState,
        elements: list[dict[str, Any]],
        strokes: list[dict[str, Any]],
        teacher_update: TeacherBoardUpdate,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Apply a teacher delta to elements/strokes and append a ``WhiteboardHistory`` row."""
        has_delta = bool(
            teacher_update.board_diff
            or teacher_update.freehand_strokes is not None
            or teacher_update.focused_element_id
            or teacher_update.artifact_key
        )
        if not has_delta:
            return elements, strokes
        next_version = state.board_version + 1
        updated_elements = apply_board_ops(
            elements, teacher_update.board_diff, actor_id="teacher", turn_index=next_version
        )
        updated_strokes = (
            simplify_freehand_strokes(teacher_update.freehand_strokes)
            if teacher_update.freehand_strokes is not None
            else strokes
        )
        state.board_version = next_version
        self._session.add(
            WhiteboardHistory(
                session_id=session_id,
                turn_id=teacher_update.turn_id,
                board_version=next_version,
                actor=WhiteboardActor.TEACHER,
                ops=self._encode_history_ops(
                    teacher_update.board_diff,
                    focused_element_id=teacher_update.focused_element_id,
                ),
                artifact_key=teacher_update.artifact_key,
            )
        )
        return updated_elements, updated_strokes

    def _apply_student_update(
        self,
        session_id: str,
        state: WhiteboardState,
        elements: list[dict[str, Any]],
        student_update: StudentBoardUpdate,
    ) -> list[dict[str, Any]]:
        """Apply a validated student delta to elements and append a ``WhiteboardHistory`` row."""
        has_delta = bool(
            student_update.actions or student_update.focused_element_id or student_update.fallback_triggered
        )
        if not has_delta:
            return elements
        next_version = state.board_version + 1
        updated_elements = apply_board_ops(
            elements,
            student_update.actions,
            actor_id=student_update.student_id,
            turn_index=next_version,
        )
        state.board_version = next_version
        self._session.add(
            WhiteboardHistory(
                session_id=session_id,
                turn_id=student_update.turn_id,
                board_version=next_version,
                actor=WhiteboardActor.STUDENT,
                ops=self._encode_history_ops(
                    student_update.actions,
                    focused_element_id=student_update.focused_element_id,
                    fallback_triggered=student_update.fallback_triggered,
                ),
                artifact_key=None,
            )
        )
        return updated_elements

    async def commit_board_turn(
        self,
        session_id: str,
        *,
        teacher_update: TeacherBoardUpdate | None = None,
        student_update: StudentBoardUpdate | None = None,
    ) -> BoardCommitResult:
        """Atomically validate version, apply teacher+student ops, and append history."""
        await self._lock_session_turn(session_id)
        state = await self.get_or_init_whiteboard_state(session_id)
        if teacher_update is not None and state.board_version != teacher_update.base_version:
            return BoardCommitResult(conflict=True, state=state)

        elements = list(state.elements or [])
        strokes = list(state.freehand_strokes or [])
        if teacher_update is not None:
            elements, strokes = self._apply_teacher_update(session_id, state, elements, strokes, teacher_update)
        if student_update is not None:
            elements = self._apply_student_update(session_id, state, elements, student_update)

        state.elements = elements
        state.freehand_strokes = strokes
        state.updated_at = datetime.now(UTC)
        self._session.add(state)
        await self._session.flush()
        await self._session.refresh(state)
        return BoardCommitResult(conflict=False, state=state)

    async def _get_turn_record(self, session_id: str, turn_id: str) -> TurnIdempotency | None:
        """Fetch an existing ``TurnIdempotency`` row for ``(session_id, turn_id)``."""
        statement = select(TurnIdempotency).where(
            col(TurnIdempotency.session_id) == session_id,
            col(TurnIdempotency.turn_id) == turn_id,
        )
        result = await self._session.execute(statement)
        return result.scalars().first()

    async def _create_turn_record(
        self,
        session_id: str,
        turn_id: str,
        now: datetime,
        expires_at: datetime,
    ) -> TurnLeaseResult:
        """Insert a fresh ``IN_PROGRESS`` turn lease record."""
        record = TurnIdempotency(
            session_id=session_id,
            turn_id=turn_id,
            status=TurnStatus.IN_PROGRESS,
            lease_expires_at=expires_at,
            updated_at=now,
        )
        self._session.add(record)
        await self._session.flush()
        await self._session.refresh(record)
        return TurnLeaseResult(
            state=TurnLeaseState.ACQUIRED,
            record=record,
            lease_expires_at=_ensure_utc(record.lease_expires_at),
        )

    async def _reclaim_turn_record(
        self,
        existing: TurnIdempotency,
        now: datetime,
        expires_at: datetime,
    ) -> TurnLeaseResult:
        """Reclaim a failed, blocked, or expired turn lease."""
        existing.status = TurnStatus.IN_PROGRESS
        existing.lease_expires_at = expires_at
        existing.updated_at = now
        self._session.add(existing)
        await self._session.flush()
        await self._session.refresh(existing)
        return TurnLeaseResult(
            state=TurnLeaseState.ACQUIRED,
            record=existing,
            lease_expires_at=_ensure_utc(existing.lease_expires_at),
        )

    async def acquire_turn_lease(
        self,
        session_id: str,
        turn_id: str,
        *,
        lease_seconds: int = 120,
    ) -> TurnLeaseResult:
        """Serialize on Postgres and acquire/replay/reject a ``(session_id, turn_id)`` lease."""
        await self._lock_session_turn(session_id)
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=lease_seconds)
        existing = await self._get_turn_record(session_id, turn_id)
        if existing is None:
            return await self._create_turn_record(session_id, turn_id, now, expires_at)

        status_value = str(existing.status)
        if status_value == TurnStatus.COMPLETED.value:
            return TurnLeaseResult(
                state=TurnLeaseState.REPLAY,
                record=existing,
                replay_payload=existing.response_payload,
            )

        lease_expiry = _ensure_utc(existing.lease_expires_at)
        if status_value == TurnStatus.IN_PROGRESS.value and lease_expiry is not None and lease_expiry > now:
            return TurnLeaseResult(state=TurnLeaseState.IN_PROGRESS, record=existing)

        return await self._reclaim_turn_record(existing, now, expires_at)

    async def get_session_usage_totals(self, session_id: str) -> tuple[int, int]:
        """Return ``(completed_turn_count, cumulative_tokens)`` for ``session_id``."""
        statement = select(TurnIdempotency).where(
            col(TurnIdempotency.session_id) == session_id,
            col(TurnIdempotency.status) == TurnStatus.COMPLETED,
        )
        result = await self._session.execute(statement)
        rows = result.scalars().all()
        total_tokens = sum(_extract_turn_tokens(row.response_payload) for row in rows)
        return len(rows), total_tokens

    async def finalize_turn_lease(
        self,
        session_id: str,
        turn_id: str,
        *,
        status: TurnStatus,
        response_payload: dict[str, Any] | None = None,
        expected_lease_expires_at: datetime | None = None,
    ) -> TurnIdempotency | None:
        """Finalize a turn lease under lock, fencing against stale lease holders."""
        await self._lock_session_turn(session_id)
        record = await self._get_turn_record(session_id, turn_id)
        if record is None:
            return None
        if expected_lease_expires_at is not None:
            current_expiry = _ensure_utc(record.lease_expires_at)
            if current_expiry != _ensure_utc(expected_lease_expires_at):
                logger.warning(
                    "turn_lease_finalize_fenced",
                    session_id=session_id,
                    turn_id=turn_id,
                    status=str(status),
                )
                return None
        record.status = status
        record.lease_expires_at = None
        record.updated_at = datetime.now(UTC)
        if response_payload is not None:
            record.response_payload = response_payload
        self._session.add(record)
        await self._session.flush()
        await self._session.refresh(record)
        return record
