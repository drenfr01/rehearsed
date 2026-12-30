"""Parameter bundle dataclasses for database repository operations."""

from dataclasses import dataclass
from typing import Any

from app.models.agent import VoicePitch, VoiceType
from app.models.feedback import FeedbackType


@dataclass(frozen=True, slots=True)
class AgentVoiceCreateData:
    """Data required to persist a prebuilt or custom Voice Design agent voice."""

    voice_name: str
    display_name: str | None = None
    voice_type: VoiceType | str = VoiceType.PREBUILT
    prompt: str | None = None
    base_voice: str | None = None
    gender: str | None = None
    pitch: VoicePitch | str | None = None
    accent: str | None = None
    live_fallback_voice_name: str | None = None


@dataclass(frozen=True, slots=True)
class ScenarioCreateData:
    """Data required to create a global or user-local scenario."""

    name: str
    description: str
    overview: str
    system_instructions: str
    initial_prompt: str
    teaching_objectives: str
    owner_id: int | None = None
    whiteboard_enabled: bool = False
    in_the_moment_feedback_enabled: bool = True
    initial_whiteboard_state: dict[str, Any] | None = None
    representation_rules: str = ""


@dataclass(frozen=True, slots=True)
class ScenarioUpdateData:
    """Partial update fields for a scenario."""

    name: str | None = None
    description: str | None = None
    overview: str | None = None
    system_instructions: str | None = None
    initial_prompt: str | None = None
    teaching_objectives: str | None = None
    whiteboard_enabled: bool | None = None
    in_the_moment_feedback_enabled: bool | None = None
    initial_whiteboard_state: dict[str, Any] | None = None
    representation_rules: str | None = None


@dataclass(frozen=True, slots=True)
class AgentCreateData:
    """Data required to create a global or user-local agent."""

    agent_id: str
    name: str
    scenario_id: int
    agent_personality_id: int
    voice_id: int | None = None
    display_text_color: str = ""
    avatar_gcs_uri: str = ""
    objective: str = ""
    instructions: str = ""
    constraints: str = ""
    context: str = ""
    owner_id: int | None = None


@dataclass(frozen=True, slots=True)
class AgentUpdateData:
    """Partial update fields for an agent."""

    name: str | None = None
    voice_id: int | None = None
    display_text_color: str | None = None
    avatar_gcs_uri: str | None = None
    objective: str | None = None
    instructions: str | None = None
    constraints: str | None = None
    context: str | None = None
    scenario_id: int | None = None
    agent_personality_id: int | None = None
    clear_voice: bool = False


@dataclass(frozen=True, slots=True)
class FeedbackCreateData:
    """Data required to create global or user-local feedback configuration."""

    feedback_type: FeedbackType | str
    scenario_id: int
    objective: str
    instructions: str
    constraints: str
    context: str
    output_format: str = ""
    owner_id: int | None = None


@dataclass(frozen=True, slots=True)
class FeedbackUpdateData:
    """Partial update fields for feedback configuration."""

    feedback_type: FeedbackType | str | None = None
    scenario_id: int | None = None
    objective: str | None = None
    instructions: str | None = None
    constraints: str | None = None
    context: str | None = None
    output_format: str | None = None
