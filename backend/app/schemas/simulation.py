"""Pydantic DTOs for simulation practice run endpoints."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.simulation import OrchestratorBackend, SimulationMode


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
