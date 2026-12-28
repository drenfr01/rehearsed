"""Static cache-friendly prompt builders and multimodal history callbacks for ADK."""

from collections.abc import Sequence

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from app.core.adk.types import HistorySummary, InlineFeedbackConfig, StudentProfile
from app.core.prompts.feedback import format_feedback_instructions
from app.core.prompts.students import STUDENT_SYSTEM_INSTRUCTIONS_TEMPLATE


def build_student_system_instruction(
    student: StudentProfile,
    *,
    representation_rules: str = "",
) -> str:
    """Build a byte-identical static system instruction prefix for Gemini implicit caching."""
    persona_header = student.objective.strip()
    base = STUDENT_SYSTEM_INSTRUCTIONS_TEMPLATE.format(
        objective_and_persona=persona_header,
        instructions=student.instructions.strip(),
        constraints=student.constraints.strip(),
        context=student.context.strip(),
        personality=student.personality_description.strip(),
    ).strip()
    if representation_rules.strip():
        return f"{base}\n\n<REPRESENTATION_RULES>\n{representation_rules.strip()}\n</REPRESENTATION_RULES>"
    return base


def build_inline_feedback_prompt(
    *,
    config: InlineFeedbackConfig,
    teacher_text: str,
    student_name: str,
    student_reply: str,
    recent_history: Sequence[HistorySummary] = (),
) -> str:
    """Build a focused coaching prompt evaluating a single teacher-student exchange."""
    instructions = format_feedback_instructions(
        objective=config.objective,
        instructions=config.instructions,
        constraints=config.constraints,
        context=config.context,
        output_format=config.output_format,
    ).strip()
    history_lines = [f"{item.speaker}: {item.text}" for item in list(recent_history)[-4:]]
    history_block = "\n".join(history_lines) if history_lines else "(no prior turns)"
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
