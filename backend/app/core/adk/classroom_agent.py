"""Lean single-agent ADK student builder and session history extraction helpers."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from google import genai
from google.adk.agents import LlmAgent
from google.adk.events import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.planners import BuiltInPlanner
from google.genai import types

from app.core.adk.models import ConfiguredGemini, build_thinking_config
from app.core.adk.prompts import (
    ClassroomHistoryCallbackConfig,
    build_classroom_contents_callback,
    build_student_system_instruction,
    extract_visible_text,
    resolve_event_speaker,
)
from app.core.adk.types import (
    HistorySummary,
    ScenarioTurnSnapshot,
    StudentProfile,
    resolve_agent_config,
)
from app.core.config import settings
from app.models.agent_llm_config import AgentType

CLASSROOM_STUDENT_AGENT_NAME = "classroom_student"

GeminiModelFactory = Callable[[str, genai.Client], BaseLlm]


def _default_model_factory(model_name: str, client: genai.Client) -> BaseLlm:
    """Construct a ``ConfiguredGemini`` instance bound to ``client``."""
    return ConfiguredGemini(model=model_name, client=client)


def extract_non_thought_text(parts: Sequence[types.Part] | None) -> str:
    """Concatenate visible text parts, excluding Gemini thought parts."""
    return extract_visible_text(parts)


def build_student_display_name_map(students: Sequence[StudentProfile]) -> dict[str, str]:
    """Map student IDs to human-readable display names."""
    return {student.id: student.name for student in students}


def extract_recent_history(
    events: Sequence[Event],
    *,
    student_names: Mapping[str, str] | None = None,
) -> list[HistorySummary]:
    """Summarize prior visible text events in the ADK session using human display names."""
    names = student_names or {}
    summaries: list[HistorySummary] = []
    for event in events:
        if not event.content or not event.content.parts:
            continue
        text = extract_visible_text(event.content.parts).strip()
        if not text:
            continue
        if event.author == "user":
            speaker = "Teacher"
        else:
            _, speaker = resolve_event_speaker(event, names)
        summaries.append(HistorySummary(speaker=speaker, text=text))
    return summaries


@dataclass(frozen=True, slots=True)
class StudentAgentBuildRequest:
    """Bundled parameters for constructing a per-turn student ``LlmAgent``."""

    student: StudentProfile
    snapshot: ScenarioTurnSnapshot
    genai_client: genai.Client
    model_factory: GeminiModelFactory = _default_model_factory
    current_turn_image_bytes: bytes | None = None
    prior_history_sink: list[HistorySummary] | None = None


def build_student_agent(spec: StudentAgentBuildRequest) -> LlmAgent:
    """Construct one stateless student ``LlmAgent`` with static prefix and clean history callback."""
    student_cfg = resolve_agent_config(spec.snapshot.agent_configs, AgentType.STUDENT_AGENT)
    max_output_tokens = (
        settings.MAX_OUTPUT_TOKENS_STUDENT_WHITEBOARD
        if spec.snapshot.whiteboard_enabled
        else settings.MAX_OUTPUT_TOKENS_STUDENT
    )
    instruction = build_student_system_instruction(
        spec.student,
        representation_rules=spec.snapshot.representation_rules,
    )
    callback_cfg = ClassroomHistoryCallbackConfig(
        selected_student_id=spec.student.id,
        student_names=build_student_display_name_map(spec.snapshot.students),
        current_turn_image_bytes=spec.current_turn_image_bytes,
        prior_history_sink=spec.prior_history_sink,
    )
    planner = BuiltInPlanner(thinking_config=build_thinking_config(student_cfg.thinking_level, include_thoughts=False))
    return LlmAgent(
        name=CLASSROOM_STUDENT_AGENT_NAME,
        model=spec.model_factory(student_cfg.model_name, spec.genai_client),
        static_instruction=instruction,
        include_contents="none",
        planner=planner,
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
        before_model_callback=build_classroom_contents_callback(callback_cfg),
        generate_content_config=types.GenerateContentConfig(
            temperature=settings.DEFAULT_LLM_TEMPERATURE,
            max_output_tokens=max_output_tokens,
        ),
    )
