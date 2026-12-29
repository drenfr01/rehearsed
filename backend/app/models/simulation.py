"""Simulation run, turn idempotency, inline feedback, and whiteboard models."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlmodel import Field

from app.models.base import BaseModel, enum_check_constraint, json_column


class SimulationMode(StrEnum):
    """Practice run interaction mode."""

    CLASSROOM = "classroom"
    ONE_ON_ONE = "one_on_one"


class OrchestratorBackend(StrEnum):
    """Orchestration engine pinned to a simulation run at creation."""

    LANGGRAPH = "langgraph"
    ADK = "adk"


class TurnStatus(StrEnum):
    """Lifecycle status for idempotent classroom turns."""

    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"


class InlineFeedbackStatus(StrEnum):
    """Persistence status for turn-level inline coaching feedback."""

    READY = "ready"
    FAILED = "failed"


class WhiteboardActor(StrEnum):
    """Source actor for an append-only whiteboard mutation."""

    TEACHER = "teacher"
    STUDENT = "student"
    SYSTEM = "system"


class SimulationSession(BaseModel, table=True):
    """A single classroom or 1-on-1 practice run decoupled from login auth."""

    __tablename__ = "simulation_session"
    __table_args__ = (
        enum_check_constraint("mode", SimulationMode, "ck_simulation_session_mode"),
        enum_check_constraint("orchestrator_backend", OrchestratorBackend, "ck_simulation_session_backend"),
    )

    id: str = Field(primary_key=True)
    user_id: int = Field(
        sa_column=Column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    scenario_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("scenario.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    mode: SimulationMode = Field(
        default=SimulationMode.CLASSROOM,
        sa_column=Column(String(32), nullable=False, server_default=SimulationMode.CLASSROOM.value),
    )
    scenario_snapshot: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=json_column(nullable=False),
    )
    orchestrator_backend: OrchestratorBackend = Field(
        default=OrchestratorBackend.ADK,
        sa_column=Column(String(32), nullable=False, server_default=OrchestratorBackend.ADK.value),
    )
    research_subject_id: str = Field(sa_column=Column(String(64), nullable=False, index=True))
    app_version: str = Field(sa_column=Column(String(64), nullable=False))
    prompt_template_version: str = Field(sa_column=Column(String(64), nullable=False))
    resolved_llm_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=json_column(nullable=False),
    )


class TurnIdempotency(BaseModel, table=True):
    """Stateful turn idempotency lease and replayable result payload."""

    __tablename__ = "turn_idempotency"
    __table_args__ = (
        UniqueConstraint("session_id", "turn_id", name="uq_turn_idempotency_session_turn"),
        enum_check_constraint("status", TurnStatus, "ck_turn_idempotency_status"),
    )

    id: int = Field(default=None, primary_key=True)
    session_id: str = Field(
        sa_column=Column(String, ForeignKey("simulation_session.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    turn_id: str = Field(sa_column=Column(String(64), nullable=False))
    status: TurnStatus = Field(
        default=TurnStatus.IN_PROGRESS,
        sa_column=Column(String(32), nullable=False, server_default=TurnStatus.IN_PROGRESS.value),
    )
    lease_expires_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    response_payload: dict[str, Any] | None = Field(
        default=None,
        sa_column=json_column(nullable=True),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class InlineFeedbackRecord(BaseModel, table=True):
    """Turn-keyed inline coaching feedback stored outside ADK session events."""

    __tablename__ = "inline_feedback"
    __table_args__ = (
        UniqueConstraint("session_id", "turn_id", name="uq_inline_feedback_session_turn"),
        enum_check_constraint("status", InlineFeedbackStatus, "ck_inline_feedback_status"),
    )

    id: int = Field(default=None, primary_key=True)
    session_id: str = Field(
        sa_column=Column(String, ForeignKey("simulation_session.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    turn_id: str = Field(sa_column=Column(String(64), nullable=False))
    feedback_items: list[str] = Field(
        default_factory=list,
        sa_column=json_column(nullable=False),
    )
    status: InlineFeedbackStatus = Field(
        default=InlineFeedbackStatus.READY,
        sa_column=Column(String(32), nullable=False, server_default=InlineFeedbackStatus.READY.value),
    )


class WhiteboardState(BaseModel, table=True):
    """Compact authoritative whiteboard state per simulation run."""

    __tablename__ = "whiteboard_state"

    session_id: str = Field(
        sa_column=Column(String, ForeignKey("simulation_session.id", ondelete="CASCADE"), primary_key=True)
    )
    board_version: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    elements: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=json_column(nullable=False),
    )
    freehand_strokes: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=json_column(nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class WhiteboardHistory(BaseModel, table=True):
    """Append-only audit log of whiteboard mutations and artifact references."""

    __tablename__ = "whiteboard_history"
    __table_args__ = (enum_check_constraint("actor", WhiteboardActor, "ck_whiteboard_history_actor"),)

    id: int = Field(default=None, primary_key=True)
    session_id: str = Field(
        sa_column=Column(String, ForeignKey("simulation_session.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    turn_id: str = Field(sa_column=Column(String(64), nullable=False))
    board_version: int = Field(sa_column=Column(Integer, nullable=False))
    actor: WhiteboardActor = Field(sa_column=Column(String(32), nullable=False))
    ops: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=json_column(nullable=False),
    )
    artifact_key: str | None = Field(
        default=None,
        sa_column=Column(String(512), nullable=True),
    )


class ActiveLiveConnection(BaseModel, table=True):
    """Multi-instance Postgres lease and rate-limit record for 1-on-1 Live WebSockets."""

    __tablename__ = "active_live_connection"
    __table_args__ = (Index("ix_active_live_connection_user_created", "user_id", "created_at"),)

    id: str = Field(primary_key=True)
    user_id: int = Field(
        sa_column=Column(Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    run_id: str | None = Field(
        default=None,
        sa_column=Column(String, ForeignKey("simulation_session.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    resumption_handle: str | None = Field(
        default=None,
        sa_column=Column(String(512), nullable=True),
    )
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )
    disconnected_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
