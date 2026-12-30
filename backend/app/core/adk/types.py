"""Frozen data structures shared across the ADK classroom orchestrator."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.core.config import settings
from app.models.agent_llm_config import AgentType, ThinkingLevel

DEFAULT_THINKING_LEVELS: dict[AgentType, ThinkingLevel] = {
    AgentType.VOICE_INGRESS: ThinkingLevel.MINIMAL,
    AgentType.STUDENT_CHOICE_AGENT: ThinkingLevel.MINIMAL,
    AgentType.STUDENT_AGENT: ThinkingLevel.LOW,
    AgentType.INLINE_FEEDBACK: ThinkingLevel.LOW,
    AgentType.SUMMARY_FEEDBACK: ThinkingLevel.MEDIUM,
    AgentType.GEMINI_LIVE: ThinkingLevel.MINIMAL,
}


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


def resolve_agent_config(
    agent_configs: Mapping[str, AgentRuntimeConfig],
    agent_type: AgentType,
) -> AgentRuntimeConfig:
    """Look up DB-configured model and thinking level for ``agent_type`` with safe fallbacks."""
    cfg = agent_configs.get(agent_type.value)
    if cfg is not None:
        return cfg
    if agent_type == AgentType.STUDENT_CHOICE_AGENT:
        fallback_model = settings.LLM_ANSWERING_STUDENT_MODEL
    elif agent_type == AgentType.GEMINI_LIVE:
        fallback_model = settings.GEMINI_LIVE_MODEL
    else:
        fallback_model = settings.LLM_MODEL
    default_level = DEFAULT_THINKING_LEVELS.get(agent_type, ThinkingLevel.LOW)
    return AgentRuntimeConfig(model_name=fallback_model, thinking_level=default_level)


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
    has_persisted_run: bool = True
    extra_metadata: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SessionMessageEntry:
    """Single message event extracted from an ADK session."""

    author: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class InlineFeedbackEntry:
    """Persisted inline feedback record summary tied to a turn ID."""

    turn_id: str
    status: str
    items: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    """Typed session snapshot combining ADK events and ``public.inline_feedback``."""

    run_id: str
    messages: list[SessionMessageEntry] = field(default_factory=list)
    inline_feedback: list[InlineFeedbackEntry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize snapshot to a plain dict for the ``ClassroomOrchestrator`` protocol."""
        return {
            "run_id": self.run_id,
            "messages": [{"author": m.author, "text": m.text, "metadata": m.metadata} for m in self.messages],
            "inline_feedback": [
                {"turn_id": f.turn_id, "status": f.status, "items": f.items} for f in self.inline_feedback
            ],
        }
