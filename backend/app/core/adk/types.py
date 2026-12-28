"""Frozen data structures shared across the ADK classroom orchestrator."""

from dataclasses import dataclass, field

from app.models.agent_llm_config import ThinkingLevel


@dataclass(frozen=True, slots=True)
class StudentProfile:
    """Immutable snapshot of a classroom student agent persona."""

    id: str
    name: str
    objective: str = ""
    instructions: str = ""
    constraints: str = ""
    context: str = ""
    personality_description: str = ""
    voice_name: str = ""
    display_text_color: str = ""


@dataclass(frozen=True, slots=True)
class InlineFeedbackConfig:
    """Immutable snapshot of a scenario's inline coaching feedback prompt."""

    objective: str
    instructions: str
    constraints: str
    context: str
    output_format: str = ""


@dataclass(frozen=True, slots=True)
class AgentRuntimeConfig:
    """Resolved model name and Gemini thinking level for a single agent role."""

    model_name: str
    thinking_level: ThinkingLevel = ThinkingLevel.LOW


@dataclass(frozen=True, slots=True)
class HistorySummary:
    """Compact text-only representation of a prior conversation turn."""

    speaker: str
    text: str


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    """Result of selecting which student should respond to a teacher turn."""

    selected_student: StudentProfile
    router_ms: float
    used_fast_path: bool


@dataclass(frozen=True, slots=True)
class ScenarioTurnSnapshot:
    """Database-loaded scenario, student, and LLM config bundle for one turn."""

    scenario_id: int
    scenario_name: str
    whiteboard_enabled: bool
    in_the_moment_feedback_enabled: bool
    students: tuple[StudentProfile, ...]
    agent_configs: dict[str, AgentRuntimeConfig]
    research_subject_id: str
    app_version: str
    prompt_template_version: str
    representation_rules: str = ""
    inline_feedback_config: InlineFeedbackConfig | None = None
    extra_metadata: dict[str, str] = field(default_factory=dict)
