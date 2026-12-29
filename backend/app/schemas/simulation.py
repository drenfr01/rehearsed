"""Pydantic DTOs for simulation practice run endpoints and snapshots."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.simulation import OrchestratorBackend, SimulationMode


class ScenarioSnapshotData(BaseModel):
    """Frozen scenario metadata captured at simulation run creation."""

    id: int
    name: str
    description: str
    overview: str
    system_instructions: str
    initial_prompt: str
    teaching_objectives: str
    whiteboard_enabled: bool
    in_the_moment_feedback_enabled: bool
    initial_whiteboard_state: dict[str, Any] | None
    representation_rules: str


class AgentSnapshotData(BaseModel):
    """Frozen student agent configuration captured at run creation."""

    id: str
    name: str
    personality: str
    voice: str
    display_text_color: str
    objective: str
    instructions: str
    constraints: str
    context: str


class FeedbackSnapshotData(BaseModel):
    """Frozen inline and summary feedback configs captured at run creation."""

    inline: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None


class SimulationScenarioSnapshot(BaseModel):
    """Typed immutable snapshot persisted on ``SimulationSession.scenario_snapshot``."""

    scenario: ScenarioSnapshotData
    agents: list[AgentSnapshotData]
    feedback: FeedbackSnapshotData


class SimulationSessionCreateRequest(BaseModel):
    """Request payload for creating a new simulation practice run."""

    scenario_id: int = Field(..., description="Scenario ID for the practice run")
    mode: SimulationMode = Field(
        default=SimulationMode.CLASSROOM,
        description="Interaction mode (classroom or one_on_one)",
    )
    orchestrator_backend: OrchestratorBackend = Field(
        default=OrchestratorBackend.LANGGRAPH,
        description="Orchestrator backend pinned at run creation",
    )


class SimulationSessionSummaryResponse(BaseModel):
    """Lightweight summary DTO returned by list endpoints without heavy JSONB snapshots."""

    id: str = Field(..., description="Run UUID (shared as ADK session_id)")
    user_id: int = Field(..., description="Owning user ID")
    scenario_id: int | None = Field(default=None, description="Source scenario ID (None if deleted)")
    mode: SimulationMode = Field(..., description="Interaction mode")
    orchestrator_backend: OrchestratorBackend = Field(..., description="Pinned orchestrator backend")
    research_subject_id: str = Field(..., description="Opaque pseudonymized subject ID")
    app_version: str = Field(..., description="Application version at run creation")
    prompt_template_version: str = Field(..., description="Prompt template version at run creation")
    created_at: datetime = Field(..., description="Creation timestamp")


class SimulationSessionResponse(SimulationSessionSummaryResponse):
    """Full response DTO describing a simulation practice run including frozen snapshots."""

    scenario_snapshot: dict[str, Any] = Field(..., description="Frozen scenario/agents/feedback snapshot")
    resolved_llm_config: dict[str, Any] = Field(..., description="Resolved model and thinking_level snapshot")


class DeleteSimulationSessionResponse(BaseModel):
    """Confirmation payload returned when deleting a simulation run."""

    message: str = Field(..., description="Deletion confirmation message")
