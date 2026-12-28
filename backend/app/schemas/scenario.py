"""Scenario-related Pydantic schemas."""

from datetime import datetime
from typing import Any

from pydantic import (
    BaseModel,
    Field,
    field_validator,
)

from app.models.scenario import Scenario


class ScenarioRequest(BaseModel):
    """Request model for scenario endpoint.

    Attributes:
        scenario_id: The ID of the scenario to get.
    """

    scenario_id: int = Field(default=None, description="The ID of the scenario to get")


class ScenarioResponse(BaseModel):
    """Response model for scenario endpoint.

    Attributes:
        scenario: The scenario to get.
    """

    scenarios: Scenario = Field(default=None, description="A scenario")


class AddScenarioRequest(BaseModel):
    """Request model for scenario endpoint.

    Attributes:
        scenario: The scenario to add.
    """

    scenario: Scenario = Field(default=None, description="The scenario to add")


class AddScenarioResponse(BaseModel):
    """Response model for scenario endpoint.

    Attributes:
        scenario: The scenario to add.
    """

    scenario_id: int = Field(default=None, description="The ID of the scenario that was added")


# ========== Admin Scenario Schemas ==========


class ScenarioCreateRequest(BaseModel):
    """Request model for creating a scenario.

    Attributes:
        name: Name of the scenario
        description: Description of the scenario
        overview: Overview of the scenario
        system_instructions: System instructions for the scenario
        initial_prompt: Initial prompt for the scenario
        teaching_objectives: Teaching objectives for the scenario
    """

    name: str = Field(..., description="Name of the scenario", min_length=2)
    description: str = Field(..., description="Description of the scenario", min_length=10)
    overview: str = Field(..., description="Overview of the scenario", min_length=10)
    system_instructions: str = Field(..., description="System instructions for the scenario", min_length=10)
    initial_prompt: str = Field(..., description="Initial prompt for the scenario", min_length=5)
    teaching_objectives: str = Field(..., description="Teaching objectives for the scenario", min_length=5)
    whiteboard_enabled: bool = Field(default=False, description="Enable shared whiteboard for this scenario")
    in_the_moment_feedback_enabled: bool = Field(
        default=True, description="Enable inline coaching feedback during turns"
    )
    initial_whiteboard_state: dict[str, Any] | None = Field(
        default=None, description="Optional Turn-0 whiteboard seed state"
    )
    representation_rules: str = Field(default="", description="Math representation guidelines for student agents")


class ScenarioUpdateRequest(BaseModel):
    """Request model for updating a scenario.

    Attributes:
        name: Optional new name
        description: Optional new description
        overview: Optional new overview
        system_instructions: Optional new system instructions
        initial_prompt: Optional new initial prompt
        teaching_objectives: Optional new teaching objectives
    """

    name: str | None = Field(None, description="Name of the scenario", min_length=2)
    description: str | None = Field(None, description="Description of the scenario", min_length=10)
    overview: str | None = Field(None, description="Overview of the scenario", min_length=10)
    system_instructions: str | None = Field(None, description="System instructions for the scenario", min_length=10)
    initial_prompt: str | None = Field(None, description="Initial prompt for the scenario", min_length=5)
    teaching_objectives: str | None = Field(None, description="Teaching objectives for the scenario", min_length=5)
    whiteboard_enabled: bool | None = Field(None, description="Enable shared whiteboard for this scenario")
    in_the_moment_feedback_enabled: bool | None = Field(
        None, description="Enable inline coaching feedback during turns"
    )
    initial_whiteboard_state: dict[str, Any] | None = Field(None, description="Optional Turn-0 whiteboard seed state")
    representation_rules: str | None = Field(None, description="Math representation guidelines for student agents")


class ScenarioAdminResponse(BaseModel):
    """Response model for scenario operations.

    Attributes:
        id: Scenario ID
        name: Name of the scenario
        description: Description of the scenario
        overview: Overview of the scenario
        system_instructions: System instructions for the scenario
        initial_prompt: Initial prompt for the scenario
        teaching_objectives: Teaching objectives for the scenario
        created_at: When the scenario was created
        owner_id: Owner user ID (None means global)
        is_global: Whether this is a global scenario
    """

    id: int = Field(..., description="Scenario ID")
    name: str = Field(..., description="Name of the scenario")
    description: str = Field(..., description="Description of the scenario")
    overview: str = Field(..., description="Overview of the scenario")
    system_instructions: str = Field(..., description="System instructions for the scenario")
    initial_prompt: str = Field(..., description="Initial prompt for the scenario")
    teaching_objectives: str = Field(..., description="Teaching objectives for the scenario")
    whiteboard_enabled: bool = Field(default=False, description="Whether shared whiteboard is enabled")
    in_the_moment_feedback_enabled: bool = Field(
        default=True, description="Whether inline coaching feedback is enabled"
    )
    initial_whiteboard_state: dict[str, Any] | None = Field(
        default=None, description="Optional Turn-0 whiteboard seed state"
    )
    representation_rules: str = Field(default="", description="Math representation guidelines for student agents")
    created_at: datetime = Field(..., description="When the scenario was created")
    owner_id: int | None = Field(None, description="Owner user ID (None means global)")
    is_global: bool = Field(default=True, description="Whether this is a global scenario")


class ScenarioWithOwnerResponse(BaseModel):
    """Response model for scenario with ownership info (for scenario selection).

    Attributes:
        id: Scenario ID
        name: Name of the scenario
        description: Description of the scenario
        overview: Overview of the scenario
        system_instructions: System instructions for the scenario
        initial_prompt: Initial prompt for the scenario
        teaching_objectives: Teaching objectives for the scenario
        created_at: When the scenario was created
        owner_id: Owner user ID (None means global)
        is_global: Whether this is a global scenario
    """

    id: int = Field(..., description="Scenario ID")
    name: str = Field(..., description="Name of the scenario")
    description: str = Field(..., description="Description of the scenario")
    overview: str = Field(..., description="Overview of the scenario")
    system_instructions: str = Field(..., description="System instructions for the scenario")
    initial_prompt: str = Field(..., description="Initial prompt for the scenario")
    teaching_objectives: str = Field(..., description="Teaching objectives for the scenario")
    whiteboard_enabled: bool = Field(default=False, description="Whether shared whiteboard is enabled")
    in_the_moment_feedback_enabled: bool = Field(
        default=True, description="Whether inline coaching feedback is enabled"
    )
    initial_whiteboard_state: dict[str, Any] | None = Field(
        default=None, description="Optional Turn-0 whiteboard seed state"
    )
    representation_rules: str = Field(default="", description="Math representation guidelines for student agents")
    created_at: datetime | None = Field(None, description="When the scenario was created")
    owner_id: int | None = Field(None, description="Owner user ID (None means global)")
    is_global: bool = Field(default=True, description="Whether this is a global scenario")


class DeleteScenarioResponse(BaseModel):
    """Response model for scenario deletion.

    Attributes:
        message: Success message
    """

    message: str = Field(..., description="Success message")
