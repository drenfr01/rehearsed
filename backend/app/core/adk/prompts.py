"""Static cache-friendly prompt builders and transient multimodal history callbacks for ADK."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from google.adk.agents.callback_context import CallbackContext
from google.adk.events import Event
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from app.core.adk.types import HistorySummary, InlineFeedbackConfig, StudentProfile
from app.core.prompts.feedback import format_feedback_instructions
from app.core.prompts.students import STUDENT_SYSTEM_INSTRUCTIONS_TEMPLATE
from app.core.whiteboard.validation import unwrap_whiteboard_dialogue

DEFAULT_HISTORY_EVENT_LIMIT = 80


def extract_visible_text(parts: Sequence[types.Part] | None) -> str:
    """Concatenate visible text parts, excluding Gemini thought parts."""
    if not parts:
        return ""
    return "".join(part.text for part in parts if part.text and not getattr(part, "thought", False))


def format_conversation_history(
    history: Sequence[HistorySummary],
    *,
    student_names: Mapping[str, str] | None = None,
    max_turns: int | None = None,
    empty_label: str = "(no prior turns)",
) -> str:
    """Format conversation history entries using human-readable speaker names."""
    items = list(history)[-max_turns:] if max_turns is not None else list(history)
    if not items:
        return empty_label
    lines: list[str] = []
    for item in items:
        speaker = "Teacher" if item.speaker == "user" else item.speaker
        if student_names and speaker in student_names:
            speaker = student_names[speaker]
        lines.append(f"{speaker}: {item.text}")
    return "\n".join(lines)


_CLASSROOM_WHITEBOARD_GUIDANCE = (
    "<SHARED_WHITEBOARD>\n"
    "You share a visual whiteboard with the teacher. Emit `whiteboard_actions` when drawing helps show your thinking:\n"
    "- Use structured primitives (`add_group`, `add_box`, `add_text_note`, `add_array`, `add_number_line`, "
    "`plot_linear_equation`) for equal groups, boxes, notes/equations, grids, number lines, and linear graphs.\n"
    "- Use `add_sketch` with a clear visual `intent` and `label` for any custom freehand-style drawing "
    "(fraction bars/pies, tape diagrams, tally marks, number bonds, geometry/angles, base-ten blocks, "
    "open number-line jumps, or word-problem drawings). Specify exact counts, shading, labels, and any "
    "intentional student mistakes directly in `intent`.\n"
    "- Use `update_sketch` with `element_id` and updated `intent` to revise an existing sketch card.\n"
    "- Only target existing `element_id` values shown in `[Whiteboard]` context.\n"
    "</SHARED_WHITEBOARD>"
)


def build_student_system_instruction(
    student: StudentProfile,
    *,
    representation_rules: str = "",
    whiteboard_enabled: bool = False,
) -> str:
    """Build a byte-identical static system instruction prefix for Gemini implicit caching."""
    persona_header = student.objective.strip()
    sections = [
        STUDENT_SYSTEM_INSTRUCTIONS_TEMPLATE.format(
            objective_and_persona=persona_header,
            instructions=student.instructions.strip(),
            constraints=student.constraints.strip(),
            context=student.context.strip(),
            personality=student.personality_description.strip(),
        ).strip()
    ]
    if whiteboard_enabled:
        sections.append(_CLASSROOM_WHITEBOARD_GUIDANCE)
    if representation_rules.strip():
        sections.append(f"<REPRESENTATION_RULES>\n{representation_rules.strip()}\n</REPRESENTATION_RULES>")
    return "\n\n".join(sections)


def build_inline_feedback_prompt(
    *,
    config: InlineFeedbackConfig,
    teacher_text: str,
    student_name: str,
    student_reply: str,
    recent_history: Sequence[HistorySummary] = (),
    student_names: Mapping[str, str] | None = None,
) -> str:
    """Build a focused coaching prompt evaluating a single teacher-student exchange."""
    instructions = format_feedback_instructions(
        objective=config.objective,
        instructions=config.instructions,
        constraints=config.constraints,
        context=config.context,
        output_format=config.output_format,
    ).strip()
    history_block = format_conversation_history(
        recent_history,
        student_names=student_names,
        max_turns=DEFAULT_HISTORY_EVENT_LIMIT,
    )
    return (
        f"{instructions}\n\n"
        f"<RECENT_HISTORY>\n{history_block}\n</RECENT_HISTORY>\n\n"
        f"<LATEST_EXCHANGE>\nTeacher: {teacher_text}\n{student_name}: {student_reply}\n</LATEST_EXCHANGE>\n\n"
        'Return a JSON object matching {"feedback_items": ["..."]} with concise, actionable coaching notes.'
    )


def _is_image_part(part: types.Part) -> bool:
    """Return True if a GenAI Part carries image bytes or an image file URI."""
    inline_mime = part.inline_data.mime_type if part.inline_data is not None else None
    if inline_mime and inline_mime.startswith("image/"):
        return True
    file_mime = part.file_data.mime_type if part.file_data is not None else None
    return bool(file_mime and file_mime.startswith("image/"))


def strip_historical_images_callback(
    callback_context: CallbackContext,
    llm_request: LlmRequest,
) -> LlmResponse | None:
    """Strip ``image/*`` parts from all historical contents while preserving the latest turn."""
    del callback_context
    contents = llm_request.contents
    if not contents or len(contents) <= 1:
        return None

    for content in contents[:-1]:
        if not content.parts:
            continue
        filtered = [part for part in content.parts if not _is_image_part(part)]
        if len(filtered) != len(content.parts):
            content.parts = filtered or [types.Part(text="[historical whiteboard image omitted]")]
    return None


@dataclass(frozen=True, slots=True)
class OneOnOnePromptParams:
    """Structured scenario and agent inputs for building a 1-on-1 Live persona prompt."""

    scenario_name: str
    scenario_overview: str
    scenario_instructions: str
    agent_name: str
    agent_personality: str
    agent_objective: str
    agent_instructions: str
    agent_constraints: str
    agent_context: str


def build_one_on_one_system_prompt(params: OneOnOnePromptParams) -> str:
    """Build a system prompt for a one-on-one conversation from scenario and agent data."""
    return f"""You are {params.agent_name}, a student in a one-on-one conversation with a teacher.

## Scenario
**{params.scenario_name}**: {params.scenario_overview}

## Your Personality
{params.agent_personality}

## Your Objective
{params.agent_objective}

## Your Instructions
{params.agent_instructions}

## Constraints
{params.agent_constraints}

## Context
{params.agent_context}

## Scenario Instructions
{params.scenario_instructions}

## Conversation Guidelines
- You are having a natural, spoken conversation with a teacher
- Respond as your character would, staying in persona at all times
- Keep responses conversational and appropriately sized for spoken dialogue
- React naturally to what the teacher says, ask follow-up questions when appropriate
- If the teacher makes a mistake or says something your character would disagree with, respond authentically"""


def resolve_event_speaker(event: Event, student_names: Mapping[str, str]) -> tuple[str, str]:
    """Return ``(student_id, display_name)`` for a non-user ADK event using metadata or lookup."""
    meta = event.custom_metadata or {}
    student_id = str(meta.get("selected_student_id") or event.author)
    display_name = str(meta.get("student_name") or student_names.get(student_id, student_id))
    return student_id, display_name


def _event_to_classroom_content(
    event: Event,
    *,
    selected_student_id: str,
    student_names: Mapping[str, str],
) -> types.Content | None:
    """Convert one ADK session event into a clean, unfenced Gemini ``Content`` turn."""
    if not event.content or not event.content.parts:
        return None
    if event.author == "user":
        return types.Content(role="user", parts=list(event.content.parts))

    visible_text = unwrap_whiteboard_dialogue(extract_visible_text(event.content.parts).strip())
    if not visible_text:
        return None
    event_student_id, display_name = resolve_event_speaker(event, student_names)
    if event_student_id == selected_student_id:
        return types.Content(role="model", parts=[types.Part(text=visible_text)])
    return types.Content(role="user", parts=[types.Part(text=f"[{display_name}]: {visible_text}")])


def build_classroom_contents(
    events: Sequence[Event],
    *,
    selected_student_id: str,
    student_names: Mapping[str, str],
    current_turn_image_bytes: bytes | None = None,
    current_turn_image_mime_type: str = "image/png",
) -> list[types.Content]:
    """Assemble clean multi-student history with ``[StudentName]:`` peer labels and transient image."""
    contents: list[types.Content] = []
    for event in events:
        content = _event_to_classroom_content(
            event,
            selected_student_id=selected_student_id,
            student_names=student_names,
        )
        if content is not None:
            contents.append(content)
    while contents and contents[0].role != "user":
        contents.pop(0)
    if current_turn_image_bytes and contents:
        latest = contents[-1]
        latest_parts = list(latest.parts or [])
        latest_parts.append(
            types.Part.from_bytes(
                data=current_turn_image_bytes,
                mime_type=current_turn_image_mime_type or "image/png",
            )
        )
        contents[-1] = types.Content(role=latest.role, parts=latest_parts)
    return contents


def _capture_prior_history(
    events: Sequence[Event],
    student_names: Mapping[str, str],
    sink: list[HistorySummary],
) -> None:
    """Populate ``sink`` with prior turns (excluding the current turn's appended user message)."""
    prior_events = list(events[:-1]) if events and events[-1].author == "user" else list(events)
    sink.clear()
    for event in prior_events:
        if not event.content or not event.content.parts:
            continue
        text = extract_visible_text(event.content.parts).strip()
        if not text:
            continue
        if event.author == "user":
            sink.append(HistorySummary(speaker="Teacher", text=text))
        else:
            _, display_name = resolve_event_speaker(event, student_names)
            sink.append(HistorySummary(speaker=display_name, text=unwrap_whiteboard_dialogue(text)))


def _strip_adk_identity_suffix(llm_request: LlmRequest, agent_name: str) -> None:
    """Remove ADK's framework identity boilerplate appended by ``_IdentityLlmRequestProcessor``."""
    if not agent_name or llm_request.config is None:
        return
    sys_inst = llm_request.config.system_instruction
    if not isinstance(sys_inst, str):
        return
    identity_line = f'You are an agent. Your internal name is "{agent_name}".'
    if sys_inst.endswith(f"\n\n{identity_line}"):
        llm_request.config.system_instruction = sys_inst[: -(len(identity_line) + 2)]
    elif sys_inst == identity_line:
        llm_request.config.system_instruction = ""


@dataclass(frozen=True, slots=True)
class ClassroomHistoryCallbackConfig:
    """Configuration for the per-turn ``before_model_callback`` history builder."""

    selected_student_id: str
    student_names: Mapping[str, str] = field(default_factory=dict)
    current_turn_image_bytes: bytes | None = None
    current_turn_image_mime_type: str = "image/png"
    prior_history_sink: list[HistorySummary] | None = None
    agent_name: str = ""


def build_classroom_contents_callback(
    config: ClassroomHistoryCallbackConfig,
) -> Callable[[CallbackContext, LlmRequest], LlmResponse | None]:
    """Create a ``before_model_callback`` building clean unfenced history + transient board image."""
    frozen_names = dict(config.student_names)

    def _callback(callback_context: CallbackContext, llm_request: LlmRequest) -> LlmResponse | None:
        _strip_adk_identity_suffix(llm_request, config.agent_name)
        session = getattr(callback_context, "session", None)
        events = getattr(session, "events", None) if session is not None else None
        if events:
            if config.prior_history_sink is not None:
                _capture_prior_history(events, frozen_names, config.prior_history_sink)
            rebuilt = build_classroom_contents(
                events,
                selected_student_id=config.selected_student_id,
                student_names=frozen_names,
                current_turn_image_bytes=config.current_turn_image_bytes,
                current_turn_image_mime_type=config.current_turn_image_mime_type,
            )
            if rebuilt:
                llm_request.contents = rebuilt
        return strip_historical_images_callback(callback_context, llm_request)

    return _callback
