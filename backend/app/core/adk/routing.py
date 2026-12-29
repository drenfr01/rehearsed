"""Fast-path and enum-constrained LLM routing for selecting the answering student."""

import re
import time
from collections.abc import Sequence

from google import genai
from google.genai import types

from app.core.adk.models import build_thinking_config
from app.core.adk.types import HistorySummary, RoutingDecision, StudentProfile
from app.core.config import settings
from app.core.logging import logger
from app.models.agent_llm_config import ThinkingLevel

_MAX_ROUTER_HISTORY_TURNS = 4
_MAX_SUMMARY_CHARS = 160
_VOCATIVE_PREFIX = r"^\s*(?:(?:hey|ok|okay|well|now|so|and|but)\s+)?"
_VOCATIVE_SUFFIX = r"\s*[,:]"


def _first_name(name: str) -> str:
    """Extract the leading token of a student display name."""
    parts = name.strip().split()
    return parts[0] if parts else name.strip()


def _name_candidates(student: StudentProfile) -> list[str]:
    """Return lowercase full and first-name candidates, longest first."""
    raw = {student.name.strip().lower(), _first_name(student.name).lower()}
    return sorted((c for c in raw if c), key=len, reverse=True)


def _match_leading_vocative(normalized_text: str, students: Sequence[StudentProfile]) -> StudentProfile | None:
    """Match a student explicitly addressed at the start of the utterance (e.g. ``Sage, ...``)."""
    matches: list[StudentProfile] = []
    for student in students:
        if any(
            re.search(rf"{_VOCATIVE_PREFIX}{re.escape(c)}{_VOCATIVE_SUFFIX}", normalized_text)
            for c in _name_candidates(student)
        ):
            matches.append(student)
    return matches[0] if len(matches) == 1 else None


def _matches_student_name(normalized_text: str, student: StudentProfile) -> bool:
    """Return True if the student's full or first name appears as a standalone non-possessive mention."""
    for candidate in _name_candidates(student):
        if re.search(rf"\b{re.escape(candidate)}\b(?!['’]s\b)", normalized_text):
            return True
    return False


def fast_path_select_student(
    teacher_text: str,
    students: Sequence[StudentProfile],
    *,
    target_agent_id: str | None = None,
) -> StudentProfile | None:
    """Select a student in 0 ms via explicit ``target_agent_id``, leading vocative, or unique mention."""
    if not students:
        return None
    if target_agent_id:
        for student in students:
            if student.id == target_agent_id:
                return student

    normalized_text = teacher_text.strip().lower()
    if not normalized_text:
        return None

    vocative = _match_leading_vocative(normalized_text, students)
    if vocative is not None:
        return vocative

    matches = [student for student in students if _matches_student_name(normalized_text, student)]
    return matches[0] if len(matches) == 1 else None


def summarize_line(text: str, max_chars: int = _MAX_SUMMARY_CHARS) -> str:
    """Collapse whitespace and truncate a line for compact routing/ingress prompts."""
    single_line = " ".join(text.split())
    if len(single_line) <= max_chars:
        return single_line
    return f"{single_line[: max_chars - 3]}..."


def format_routing_context(
    students: Sequence[StudentProfile],
    recent_history: Sequence[HistorySummary],
    *,
    max_turns: int = _MAX_ROUTER_HISTORY_TURNS,
) -> list[str]:
    """Render compact student roster and recent history lines shared by router and voice ingress."""
    roster_lines = [
        f"- {student.id} ({student.name}): {summarize_line(student.objective or student.personality_description)}"
        for student in students
    ]
    tail = list(recent_history)[-max_turns:]
    history_lines = [f"- {item.speaker}: {summarize_line(item.text)}" for item in tail] or ["- (start of lesson)"]
    return ["Students:", *roster_lines, "", "Recent conversation:", *history_lines]


def build_router_prompt(
    teacher_text: str,
    students: Sequence[StudentProfile],
    recent_history: Sequence[HistorySummary],
) -> str:
    """Build a compact text-only routing prompt (last 4 turns, 1-line summaries, no images)."""
    sections = [
        "Choose the single best student ID to answer the teacher's latest utterance.",
        "Respond with exactly one ID from the allowed enum.",
        "",
        *format_routing_context(students, recent_history),
        "",
        "Teacher latest utterance:",
        summarize_line(teacher_text),
    ]
    return "\n".join(sections)


def _extract_routed_student(raw_text: str | None, students: Sequence[StudentProfile]) -> StudentProfile:
    """Map the enum router's raw output back to a ``StudentProfile``, defaulting to the first student."""
    if raw_text:
        cleaned = raw_text.strip().strip('"').strip("'")
        for student in students:
            if student.id == cleaned:
                return student
    return students[0]


async def route_student_with_llm(
    *,
    client: genai.Client,
    model_name: str,
    teacher_text: str,
    students: Sequence[StudentProfile],
    recent_history: Sequence[HistorySummary] = (),
    thinking_level: ThinkingLevel | str = ThinkingLevel.MINIMAL,
) -> RoutingDecision:
    """Select the answering student via enum-constrained Gemini generation."""
    if not students:
        raise ValueError("Cannot route a classroom turn without at least one student")

    start = time.perf_counter()
    prompt = build_router_prompt(teacher_text, students, recent_history)
    student_ids = [student.id for student in students]
    config = types.GenerateContentConfig(
        response_mime_type="text/x.enum",
        response_schema=types.Schema(type=types.Type.STRING, enum=student_ids),
        max_output_tokens=settings.MAX_OUTPUT_TOKENS_ROUTER,
        temperature=0.0,
        thinking_config=build_thinking_config(thinking_level, include_thoughts=False),
    )
    response = await client.aio.models.generate_content(
        model=model_name,
        contents=prompt,
        config=config,
    )
    selected = _extract_routed_student(getattr(response, "text", None), students)
    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
    logger.info("adk_student_routed", student_id=selected.id, router_ms=elapsed_ms, used_fast_path=False)
    return RoutingDecision(selected_student=selected, router_ms=elapsed_ms, used_fast_path=False)
