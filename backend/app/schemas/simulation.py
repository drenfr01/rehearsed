"""Pydantic DTOs for simulation practice run endpoints."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from app.core.whiteboard.schemas import FreehandStroke, WhiteboardAction
from app.models.simulation import InlineFeedbackStatus, OrchestratorBackend, SimulationMode
from app.schemas.graph import SummaryFeedbackResponse


class SimulationSessionCreateRequest(BaseModel):
    """Request payload for creating a new simulation practice run."""

    scenario_id: int = Field(..., description="Scenario ID for the practice run")
    mode: SimulationMode = Field(
        default=SimulationMode.CLASSROOM,
        description="Interaction mode (classroom or one_on_one)",
    )
    orchestrator_backend: OrchestratorBackend | None = Field(
        default=None,
        description="Optional orchestrator backend override; defaults to server ORCHESTRATOR_BACKEND",
    )


class SimulationSessionResponse(BaseModel):
    """Response DTO describing a simulation practice run."""

    id: str = Field(..., description="Run UUID (shared as ADK session_id)")
    user_id: int = Field(..., description="Owning user ID")
    scenario_id: int = Field(..., description="Source scenario ID")
    mode: SimulationMode = Field(..., description="Interaction mode")
    orchestrator_backend: OrchestratorBackend = Field(..., description="Pinned orchestrator backend")
    research_subject_id: str = Field(..., description="Opaque pseudonymized subject ID")
    app_version: str = Field(..., description="Application version at run creation")
    prompt_template_version: str = Field(..., description="Prompt template version at run creation")
    scenario_snapshot: dict[str, Any] = Field(..., description="Frozen scenario/agents/feedback snapshot")
    resolved_llm_config: dict[str, Any] = Field(..., description="Resolved model and thinking_level snapshot")
    created_at: datetime = Field(..., description="Creation timestamp")


class DeleteSimulationSessionResponse(BaseModel):
    """Confirmation payload returned when deleting a simulation run."""

    message: str = Field(..., description="Deletion confirmation message")
    deleted_artifacts: int = Field(default=0, ge=0, description="Number of session artifacts purged")
    adk_session_cleared: bool = Field(default=True, description="Whether ADK session history was purged")


class SessionTurnRequest(BaseModel):
    """Request body for executing a single ADK classroom text or audio turn over SSE."""

    turn_id: str = Field(..., min_length=1, max_length=64, description="Client-generated idempotency turn ID")
    teacher_text: str | None = Field(default=None, max_length=8000, description="Optional teacher utterance text")
    audio_base64: str | None = Field(default=None, description="Optional base64-encoded teacher audio clip")
    audio_mime_type: str = Field(
        default="audio/webm",
        max_length=64,
        description="MIME type of ``audio_base64`` (e.g. audio/webm, audio/wav)",
    )
    target_agent_id: str | None = Field(default=None, description="Optional explicit student ID click target")
    include_audio: bool = Field(default=True, description="Whether to synthesize student TTS audio")
    base_version: int | None = Field(default=None, ge=0, description="Optimistic concurrency whiteboard version")
    board_diff: list[WhiteboardAction] = Field(
        default_factory=list, description="Teacher semantic whiteboard mutations for this turn"
    )
    freehand_strokes: list[FreehandStroke] | None = Field(
        default=None, description="Optional updated teacher freehand stroke vectors"
    )
    freehand_changed: bool = Field(default=False, description="True only when freehand ink changed since last turn")
    focused_element_id: str | None = Field(
        default=None, max_length=64, description="Pinned or highlighted element ID for this turn"
    )
    snapshot_base64: str | None = Field(
        default=None, description="Optional downscaled base64 JPEG/WebP/PNG snapshot (<= 2 MB)"
    )
    snapshot_mime_type: str = Field(default="image/webp", max_length=32, description="MIME type of snapshot_base64")


class SessionMessageItem(BaseModel):
    """Single message entry returned from a simulation run snapshot."""

    author: str = Field(..., description="ADK event author ('user' or student agent ID)")
    text: str = Field(..., description="Message text content")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Turn metadata hooks")


class SessionInlineFeedbackItem(BaseModel):
    """Persisted turn-level inline coaching feedback record."""

    turn_id: str = Field(..., description="Associated turn ID")
    status: InlineFeedbackStatus = Field(..., description="Persistence status")
    items: list[str] = Field(default_factory=list, description="Coaching notes")


class SessionMessagesResponse(BaseModel):
    """Conversation transcript, inline feedback, and board version for a run."""

    run_id: str = Field(..., description="Simulation run UUID")
    board_version: int = Field(default=0, description="Current authoritative whiteboard version")
    messages: list[SessionMessageItem] = Field(default_factory=list, description="Ordered ADK messages")
    inline_feedback: list[SessionInlineFeedbackItem] = Field(
        default_factory=list, description="Persisted inline feedback items"
    )


class SessionSummaryFeedbackResponse(BaseModel):
    """Unified server-side summary feedback generated from ADK session events."""

    run_id: str = Field(..., description="Simulation run UUID")
    summary_feedback: SummaryFeedbackResponse | str = Field(
        ..., description="Structured summary feedback or fallback message"
    )


class WhiteboardStateResponse(BaseModel):
    """Authoritative whiteboard state restored on page load or 409 conflict sync."""

    run_id: str = Field(..., description="Simulation run UUID")
    board_version: int = Field(..., ge=0, description="Authoritative board version")
    elements: list[dict[str, Any]] = Field(default_factory=list, description="Structured primitives")
    freehand_strokes: list[dict[str, Any]] = Field(default_factory=list, description="Simplified freehand strokes")
    narrated_board: str = Field(default="", description="Deterministic BoardNarrator accessibility summary")


class ExportFormat(StrEnum):
    """Supported paired research export formats."""

    JSON = "json"
    CSV = "csv"
    ZIP = "zip"


class ResearchExportTurnRecord(BaseModel):
    """Single paired turn record combining ADK dialogue, board diff, artifact, and feedback."""

    turn_index: int = Field(..., ge=0)
    turn_id: str
    actor: str
    utterance_text: str
    focused_element_id: str | None = None
    board_diff: list[dict[str, Any]] = Field(default_factory=list)
    board_version: int = 0
    snapshot_file: str | None = None
    feedback_text: str = ""
    fallback_triggered: bool = False


class ResearchExportResponse(BaseModel):
    """Pseudonymized research export payload (never contains raw user_id or email)."""

    run_id: str
    research_subject_id: str
    mode: SimulationMode
    app_version: str
    prompt_template_version: str
    whiteboard_enabled: bool
    in_the_moment_feedback_enabled: bool
    scenario_snapshot: dict[str, Any]
    resolved_llm_config: dict[str, Any]
    created_at: datetime
    turns: list[ResearchExportTurnRecord] = Field(default_factory=list)
