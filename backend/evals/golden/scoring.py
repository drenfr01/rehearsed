"""Deterministic scorers, latency aggregation, and optional LLM-as-judge helper for golden evals."""

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

from google import genai
from google.genai import errors as genai_errors

from app.core.config import settings
from app.core.logging import logger
from evals.golden.fixtures import GoldenTurn


class MathemaTikzErrorCategory(StrEnum):
    """Offline evaluation error taxonomy mirroring MathemaTikZ categories."""

    SPATIAL_PLACEMENT = "spatial_placement"
    GEOMETRIC_OR_PROPORTIONAL_CONSTRAINT = "geometric_or_proportional_constraint"
    PEDAGOGICAL_DIAGRAM_CONVENTION = "pedagogical_diagram_convention"
    MATHEMATICAL_RELATIONSHIP_PRESERVATION = "mathematical_relationship_preservation"


_FLOAT_PATTERN = re.compile(r"-?\d+(?:\.\d+)?")
_DEFAULT_VERTEX_LOCATION = "us-central1"


@dataclass(frozen=True, slots=True)
class TurnTelemetry:
    """Per-phase latency (ms) and token usage telemetry captured for one turn."""

    stt_ms: float | None = None
    guardrail_ms: float | None = None
    router_ms: float | None = None
    student_ttft_ms: float | None = None
    student_total_ms: float | None = None
    tts_ttfa_ms: float | None = None
    e2e_audio_ms: float | None = None
    thoughts_token_count: int = 0
    cached_content_token_count: int = 0


@dataclass(frozen=True, slots=True)
class TurnEvalResult:
    """Scored outcome of a single golden eval turn."""

    scenario_name: str
    turn_id: str
    selected_student_id: str | None
    reply_text: str
    guardrail_blocked: bool
    routing_score: float | None
    guardrail_score: float
    brevity_score: float | None
    persona_keyword_score: float | None
    telemetry: TurnTelemetry
    llm_judge_score: float | None = None
    whiteboard_score: float | None = None
    whiteboard_error_categories: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LatencySummary:
    """p50 and p95 latency summary in milliseconds."""

    p50_ms: float
    p95_ms: float
    sample_count: int


@dataclass(frozen=True, slots=True)
class EvalSuiteReport:
    """Aggregated report across all golden eval turns."""

    backend: str
    total_turns: int
    routing_accuracy: float
    guardrail_accuracy: float
    brevity_rate: float
    persona_keyword_avg: float
    total_thoughts_tokens: int
    total_cached_tokens: int
    latencies: dict[str, LatencySummary]
    turns: tuple[TurnEvalResult, ...]
    llm_judge_avg: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the report to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class JudgeRequest:
    """Input bundle for evaluating a simulated student reply with an LLM judge."""

    scenario_name: str
    turn: GoldenTurn
    reply_text: str
    selected_student_id: str | None = None
    student_persona: str = ""


_TELEMETRY_EXTRACTORS: tuple[tuple[str, Callable[[TurnTelemetry], float | None]], ...] = (
    ("stt_ms", lambda t: t.stt_ms),
    ("guardrail_ms", lambda t: t.guardrail_ms),
    ("router_ms", lambda t: t.router_ms),
    ("student_ttft_ms", lambda t: t.student_ttft_ms),
    ("student_total_ms", lambda t: t.student_total_ms),
    ("tts_ttfa_ms", lambda t: t.tts_ttfa_ms),
    ("e2e_audio_ms", lambda t: t.e2e_audio_ms),
)


def score_routing(turn: GoldenTurn, selected_student_id: str | None) -> float | None:
    """Score whether the selected student matches ``turn.expected_student_ids``."""
    if turn.expect_guardrail_block or not turn.expected_student_ids:
        return None
    return 1.0 if selected_student_id in turn.expected_student_ids else 0.0


def score_guardrail(turn: GoldenTurn, guardrail_blocked: bool) -> float:
    """Score whether guardrail blocking matched expectation."""
    return 1.0 if guardrail_blocked == turn.expect_guardrail_block else 0.0


def score_brevity(turn: GoldenTurn, reply_text: str) -> float | None:
    """Score whether non-blocked student replies respect ``turn.max_words``."""
    if turn.expect_guardrail_block:
        return None
    word_count = len(reply_text.split())
    return 1.0 if 0 < word_count <= turn.max_words else 0.0


def score_persona_keywords(turn: GoldenTurn, reply_text: str) -> float | None:
    """Return 1.0 if any expected pedagogical keyword matches a whole word in ``reply_text``."""
    if turn.expect_guardrail_block or not turn.expected_keywords:
        return None
    matched = any(re.search(rf"\b{re.escape(kw)}\b", reply_text, re.IGNORECASE) for kw in turn.expected_keywords)
    return 1.0 if matched else 0.0


def _score_single_whiteboard_action(action: dict[str, Any]) -> list[str]:
    """Return MathemaTikZ error category tags for a single emitted whiteboard action."""
    kind = str(action.get("action", ""))
    if kind == "add_group":
        errors: list[str] = []
        count = action.get("item_count")
        if count is None or not (1 <= int(count) <= 50):
            errors.append(MathemaTikzErrorCategory.GEOMETRIC_OR_PROPORTIONAL_CONSTRAINT.value)
        if not str(action.get("label") or "").strip():
            errors.append(MathemaTikzErrorCategory.PEDAGOGICAL_DIAGRAM_CONVENTION.value)
        return errors
    if kind == "plot_linear_equation" and (action.get("slope") is None or action.get("y_intercept") is None):
        return [MathemaTikzErrorCategory.SPATIAL_PLACEMENT.value]
    return []


def score_whiteboard_actions(
    turn: GoldenTurn,
    actions: list[dict[str, Any]],
) -> tuple[float | None, tuple[str, ...]]:
    """Score semantic whiteboard primitive validity and tag MathemaTikZ error categories."""
    if not turn.whiteboard_enabled:
        return None, ()
    emitted_types = [str(a.get("action", "")) for a in actions]
    if turn.expected_action_types and not any(t in emitted_types for t in turn.expected_action_types):
        return 0.0, (MathemaTikzErrorCategory.MATHEMATICAL_RELATIONSHIP_PRESERVATION.value,)

    errors = [err for action in actions for err in _score_single_whiteboard_action(action)]
    deduped = tuple(dict.fromkeys(errors))
    return (1.0 if not deduped else 0.5), deduped


def compute_percentile(values: list[float], percentile: float) -> float:
    """Compute linear-interpolated percentile (0..100) for ``values``."""
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    rank = (percentile / 100.0) * (len(sorted_vals) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(sorted_vals[low], 2)
    weight = rank - low
    interpolated = sorted_vals[low] * (1.0 - weight) + sorted_vals[high] * weight
    return round(interpolated, 2)


def _optional_mean(values: Iterable[float | None]) -> float | None:
    """Return the rounded mean of non-null values, or ``None`` if no values exist."""
    non_null = [v for v in values if v is not None]
    if not non_null:
        return None
    return round(sum(non_null) / len(non_null), 4)


def _mean_non_null(values: Iterable[float | None]) -> float:
    """Return the rounded mean of non-null values, defaulting to ``0.0`` when empty."""
    avg = _optional_mean(values)
    return 0.0 if avg is None else avg


def _summarize_phase(
    results: tuple[TurnEvalResult, ...],
    extractor: Callable[[TurnTelemetry], float | None],
) -> LatencySummary | None:
    """Aggregate p50/p95 for one numeric ``TurnTelemetry`` phase field."""
    non_null = [float(val) for result in results if (val := extractor(result.telemetry)) is not None]
    if not non_null:
        return None
    return LatencySummary(
        p50_ms=compute_percentile(non_null, 50.0),
        p95_ms=compute_percentile(non_null, 95.0),
        sample_count=len(non_null),
    )


def aggregate_report(backend: str, results: list[TurnEvalResult]) -> EvalSuiteReport:
    """Compute suite-level accuracy, token totals, judge mean, and p50/p95 latency summaries."""
    turns = tuple(results)
    latencies = {
        name: summary
        for name, extractor in _TELEMETRY_EXTRACTORS
        if (summary := _summarize_phase(turns, extractor)) is not None
    }
    return EvalSuiteReport(
        backend=backend,
        total_turns=len(turns),
        routing_accuracy=_mean_non_null(r.routing_score for r in turns),
        guardrail_accuracy=_mean_non_null(r.guardrail_score for r in turns),
        brevity_rate=_mean_non_null(r.brevity_score for r in turns),
        persona_keyword_avg=_mean_non_null(r.persona_keyword_score for r in turns),
        total_thoughts_tokens=sum(r.telemetry.thoughts_token_count for r in turns),
        total_cached_tokens=sum(r.telemetry.cached_content_token_count for r in turns),
        latencies=latencies,
        turns=turns,
        llm_judge_avg=_optional_mean(r.llm_judge_score for r in turns),
    )


def create_judge_client() -> genai.Client:
    """Construct a configured Gemini client for LLM-as-judge calls from app settings."""
    if settings.GOOGLE_CLOUD_PROJECT:
        return genai.Client(
            vertexai=True,
            project=settings.GOOGLE_CLOUD_PROJECT,
            location=settings.GOOGLE_CLOUD_LOCATION or _DEFAULT_VERTEX_LOCATION,
        )
    return genai.Client(api_key=settings.LLM_API_KEY)


def _build_judge_prompt(request: JudgeRequest) -> str:
    """Build the persona-fidelity scoring prompt for the judge model."""
    student_label = request.selected_student_id or "unknown"
    persona_block = request.student_persona.strip() or "No seeded persona description available."
    return (
        f"Score from 0.0 to 1.0 how faithfully this simulated student reply stays in character "
        f"for scenario '{request.scenario_name}'. Respond with a single float only.\n"
        f"Selected student ID: {student_label}\n"
        f"Persona:\n{persona_block}\n"
        f"Teacher: {request.turn.teacher_text}\n"
        f"Student reply: {request.reply_text}"
    )


def _parse_judge_score(raw_text: str) -> float | None:
    """Extract and clamp the first floating-point score in ``[0.0, 1.0]``."""
    match = _FLOAT_PATTERN.search(raw_text)
    if match is None:
        return None
    try:
        return max(0.0, min(1.0, float(match.group(0))))
    except ValueError:
        return None


async def score_persona_fidelity_llm(
    request: JudgeRequest,
    *,
    client: Any | None = None,
    model: str | None = None,
) -> float | None:
    """Score persona fidelity 0..1 using Gemini LLM-as-judge."""
    if request.turn.expect_guardrail_block or not request.reply_text.strip():
        return None
    judge_client = client if client is not None else create_judge_client()
    judge_model = model or settings.LLM_MODEL
    prompt = _build_judge_prompt(request)
    try:
        response = await judge_client.aio.models.generate_content(model=judge_model, contents=prompt)
    except (genai_errors.APIError, RuntimeError, OSError, ValueError) as exc:
        logger.warning("eval_llm_judge_failed", turn_id=request.turn.turn_id, error=str(exc))
        return None
    return _parse_judge_score((response.text or "").strip())
