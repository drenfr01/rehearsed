"""Fast-path, Gemini Decision 2, and generative fallback routing for selecting the answering student."""

import re
import time
from collections.abc import Mapping, Sequence

from google import genai
from google.genai import decisions as genai_decisions
from google.genai import types
from langfuse import observe

from app.core.adk.models import build_thinking_config
from app.core.adk.types import HistorySummary, RoutingDecision, StudentProfile
from app.core.config import settings
from app.core.logging import logger
from app.models.agent_llm_config import ThinkingLevel

GEMINI_DECISION_2_MODEL = "gemini-decision-2"

_DECISION_QUESTION_ID = "answering_student"
_MAX_ROUTER_HISTORY_EVENTS = 80
_MAX_SUMMARY_CHARS = 160
_MAX_OBJECTIVE_CHARS = 900
_MAX_INSTRUCTIONS_CHARS = 400
_VOCATIVE_PREFIX = r"^\s*(?:(?:hey|ok|okay|well|now|so|and|but)\s+)?"
_VOCATIVE_SUFFIX = r"\s*[,:]"
_TRAILING_VOCATIVE_PREFIX = r",\s*"
_TRAILING_VOCATIVE_SUFFIX = r"\s*[.?!]*\s*$"
_OTHER_VOCATIVE_BOUNDARY = r"(?:^|[\s—–\-.;:!?])"
_HANDOFF_CUE_RE = re.compile(
    r"\b(?:"
    r"(?:someone|anyone|anybody|who)\s+else"
    r"|another\s+(?:student|classmate|person)"
    r"|different\s+(?:student|classmate|person)"
    r"|other\s+students?"
    r"|does\s+anyone"
    r"|can\s+(?:someone|anyone|another)"
    r"|what\s+do\s+(?:you\s+all|y'all|others|everyone)"
    r")\b",
    re.IGNORECASE,
)

ROUTER_RULES_INSTRUCTIONS = (
    "Select which single student should respond to the teacher's latest utterance.\n"
    "Follow these rules in priority order:\n"
    "1. Look at the conversation history. Messages prefixed with [StudentName] indicate which student spoke.\n"
    "2. If the teacher directly addresses or specifies a student by name to answer, pick that student.\n"
    "3. If the teacher asks for a different student, someone else, or 'anyone else' to respond "
    "(including asking someone to build on, add to, or disagree with a named student), "
    "pick a student who has NOT yet spoken in the recent conversation.\n"
    "4. If the teacher asks a follow-up question about a specific student's previous answer, pick that student.\n"
    "5. Otherwise, pick the most appropriate student based on the question, speaking order instructions, "
    "and their profile."
)


def is_decision_model(model_name: str) -> bool:
    """Return True when ``model_name`` belongs to the Gemini Decisions API family."""
    return model_name.strip().lower().startswith("gemini-decision")


def _first_name(name: str) -> str:
    """Extract the leading token of a student display name."""
    parts = name.strip().split()
    return parts[0] if parts else name.strip()


def _name_candidates(student: StudentProfile) -> list[str]:
    """Return lowercase full and first-name candidates, longest first."""
    raw = {student.name.strip().lower(), _first_name(student.name).lower()}
    return sorted((c for c in raw if c), key=len, reverse=True)


def _match_vocative_pattern(
    normalized_text: str,
    students: Sequence[StudentProfile],
    *,
    prefix: str,
    suffix: str,
) -> StudentProfile | None:
    """Return the unique student matching a leading or trailing vocative regex."""
    matches: list[StudentProfile] = []
    for student in students:
        if any(
            re.search(rf"{prefix}{re.escape(candidate)}{suffix}", normalized_text)
            for candidate in _name_candidates(student)
        ):
            matches.append(student)
    return matches[0] if len(matches) == 1 else None


def _has_other_student_vocative(
    normalized_text: str,
    matched: StudentProfile,
    students: Sequence[StudentProfile],
) -> bool:
    """Return True if another student is also addressed as a vocative in ``normalized_text``."""
    for student in students:
        if student.id == matched.id:
            continue
        for candidate in _name_candidates(student):
            escaped = re.escape(candidate)
            if re.search(rf"{_OTHER_VOCATIVE_BOUNDARY}{escaped}{_VOCATIVE_SUFFIX}", normalized_text):
                return True
            if re.search(rf"{_TRAILING_VOCATIVE_PREFIX}{escaped}{_TRAILING_VOCATIVE_SUFFIX}", normalized_text):
                return True
    return False


def fast_path_select_student(
    teacher_text: str,
    students: Sequence[StudentProfile],
    *,
    target_agent_id: str | None = None,
) -> StudentProfile | None:
    """Select a student in 0 ms via ``target_agent_id``, 1-student roster, or unambiguous vocative."""
    if not students:
        return None
    if target_agent_id:
        for student in students:
            if student.id == target_agent_id:
                return student
    if len(students) == 1:
        return students[0]

    normalized_text = teacher_text.strip().lower()
    if not normalized_text or _HANDOFF_CUE_RE.search(normalized_text):
        return None

    matched = _match_vocative_pattern(
        normalized_text,
        students,
        prefix=_VOCATIVE_PREFIX,
        suffix=_VOCATIVE_SUFFIX,
    ) or _match_vocative_pattern(
        normalized_text,
        students,
        prefix=_TRAILING_VOCATIVE_PREFIX,
        suffix=_TRAILING_VOCATIVE_SUFFIX,
    )
    if matched is None or _has_other_student_vocative(normalized_text, matched, students):
        return None
    return matched


def summarize_line(text: str, max_chars: int = _MAX_SUMMARY_CHARS) -> str:
    """Collapse whitespace and truncate a line for compact routing/ingress prompts."""
    single_line = " ".join(text.split())
    if len(single_line) <= max_chars:
        return single_line
    return f"{single_line[: max_chars - 3]}..."


def format_student_routing_profile(student: StudentProfile) -> str:
    """Render a distinguishing routing profile preserving speaking order and math strategy."""
    parts = [f"Name: {student.name}."]
    if student.instructions.strip():
        parts.append(f"When to speak: {summarize_line(student.instructions, _MAX_INSTRUCTIONS_CHARS)}")
    if student.objective.strip():
        parts.append(f"Solution & role: {summarize_line(student.objective, _MAX_OBJECTIVE_CHARS)}")
    if student.personality_description.strip():
        parts.append(f"Personality: {summarize_line(student.personality_description, _MAX_SUMMARY_CHARS)}")
    return " ".join(parts)


def build_decision_routing_criteria(students: Sequence[StudentProfile]) -> dict[str, str]:
    """Build Gemini Decisions ``ChoiceQuestion.criteria`` keyed by ``student.id``."""
    return {student.id: format_student_routing_profile(student) for student in students}


def _speaker_label_for_history(speaker: str, student_names: Mapping[str, str]) -> str:
    """Render a history speaker as ``Teacher`` or ``[StudentName]`` for routing Rule 1."""
    if speaker in ("user", "Teacher"):
        return "Teacher"
    display_name = student_names.get(speaker, speaker)
    if display_name.startswith("[") and display_name.endswith("]"):
        return display_name
    return f"[{display_name}]"


def _build_student_name_lookup(students: Sequence[StudentProfile]) -> dict[str, str]:
    """Map raw student IDs to human-readable display names."""
    return {student.id: student.name for student in students}


def _format_history_lines(
    recent_history: Sequence[HistorySummary],
    *,
    students: Sequence[StudentProfile],
    max_turns: int = _MAX_ROUTER_HISTORY_EVENTS,
) -> list[str]:
    """Format the most recent turns with ``Teacher`` and ``[StudentName]`` prefixes."""
    name_map = _build_student_name_lookup(students)
    tail = list(recent_history)[-max_turns:]
    if not tail:
        return ["- (start of lesson)"]
    return [f"- {_speaker_label_for_history(item.speaker, name_map)}: {summarize_line(item.text)}" for item in tail]


def format_routing_context(
    students: Sequence[StudentProfile],
    recent_history: Sequence[HistorySummary],
    *,
    max_turns: int = _MAX_ROUTER_HISTORY_EVENTS,
) -> list[str]:
    """Render distinguishing student profiles and recent history shared by router and voice ingress."""
    roster_lines = [
        f"- {student.id} ({student.name}): {format_student_routing_profile(student)}" for student in students
    ]
    history_lines = _format_history_lines(recent_history, students=students, max_turns=max_turns)
    return ["Students:", *roster_lines, "", "Recent conversation:", *history_lines]


def build_decision_routing_input(
    teacher_text: str,
    recent_history: Sequence[HistorySummary],
    *,
    students: Sequence[StudentProfile] = (),
    max_turns: int = _MAX_ROUTER_HISTORY_EVENTS,
) -> str:
    """Build the shared ``input`` context passed to Gemini Decision 2."""
    history_lines = _format_history_lines(recent_history, students=students, max_turns=max_turns)
    return "\n".join(
        [
            "Recent conversation:",
            *history_lines,
            "",
            "Teacher latest utterance:",
            summarize_line(teacher_text, _MAX_INSTRUCTIONS_CHARS),
        ]
    )


def build_router_prompt(
    teacher_text: str,
    students: Sequence[StudentProfile],
    recent_history: Sequence[HistorySummary],
) -> str:
    """Build a 5-rule text-only routing prompt for generative Gemini fallback models."""
    sections = [
        ROUTER_RULES_INSTRUCTIONS,
        "Respond with exactly one student ID from the allowed enum.",
        "",
        *format_routing_context(students, recent_history),
        "",
        "Teacher latest utterance:",
        summarize_line(teacher_text, _MAX_INSTRUCTIONS_CHARS),
    ]
    return "\n".join(sections)


def _extract_routed_student(raw_text: str | None, students: Sequence[StudentProfile]) -> StudentProfile:
    """Map the router's raw ID output back to a ``StudentProfile``, defaulting to the first student."""
    if raw_text:
        cleaned = raw_text.strip().strip('"').strip("'")
        for student in students:
            if student.id == cleaned:
                return student
    return students[0]


async def _route_with_decisions_api(
    *,
    client: genai.Client,
    model_name: str,
    teacher_text: str,
    students: Sequence[StudentProfile],
    recent_history: Sequence[HistorySummary],
) -> tuple[StudentProfile, float | None]:
    """Select the answering student in a single prefill pass via Gemini Decisions API."""
    decision_input = build_decision_routing_input(teacher_text, recent_history, students=students)
    question = genai_decisions.ChoiceQuestion(
        type="choice",
        instructions=ROUTER_RULES_INSTRUCTIONS,
        criteria=build_decision_routing_criteria(students),
    )
    response = await client.aio.decisions.create(
        model=model_name,
        input=decision_input,
        questions={_DECISION_QUESTION_ID: question},
    )
    answer = (response.answers or {}).get(_DECISION_QUESTION_ID)
    raw_choice = getattr(answer, "choice", None)
    raw_confidence = getattr(answer, "confidence", None)
    confidence = float(raw_confidence) if raw_confidence is not None else None
    return _extract_routed_student(raw_choice, students), confidence


async def _route_with_generate_content(
    *,
    client: genai.Client,
    model_name: str,
    teacher_text: str,
    students: Sequence[StudentProfile],
    recent_history: Sequence[HistorySummary],
    thinking_level: ThinkingLevel | str,
) -> StudentProfile:
    """Select the answering student via enum-constrained generative Gemini fallback."""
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
    return _extract_routed_student(getattr(response, "text", None), students)


@observe(name="adk_student_router", as_type="generation", capture_input=False)
async def route_student_with_llm(
    *,
    client: genai.Client,
    model_name: str,
    teacher_text: str,
    students: Sequence[StudentProfile],
    recent_history: Sequence[HistorySummary] = (),
    thinking_level: ThinkingLevel | str = ThinkingLevel.MINIMAL,
) -> RoutingDecision:
    """Select the answering student via Gemini Decision 2 or enum-constrained generative fallback."""
    if not students:
        raise ValueError("Cannot route a classroom turn without at least one student")
    if len(students) == 1:
        logger.info("adk_student_routed", student_id=students[0].id, router_ms=0.0, used_fast_path=True)
        return RoutingDecision(selected_student=students[0], router_ms=0.0, used_fast_path=True)

    start = time.perf_counter()
    confidence: float | None = None
    backend = "decisions" if is_decision_model(model_name) else "generate_content"
    if backend == "decisions":
        selected, confidence = await _route_with_decisions_api(
            client=client,
            model_name=model_name,
            teacher_text=teacher_text,
            students=students,
            recent_history=recent_history,
        )
    else:
        selected = await _route_with_generate_content(
            client=client,
            model_name=model_name,
            teacher_text=teacher_text,
            students=students,
            recent_history=recent_history,
            thinking_level=thinking_level,
        )
    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
    logger.info(
        "adk_student_routed",
        student_id=selected.id,
        router_ms=elapsed_ms,
        used_fast_path=False,
        router_backend=backend,
        router_model=model_name,
        confidence=confidence,
    )
    return RoutingDecision(selected_student=selected, router_ms=elapsed_ms, used_fast_path=False)
