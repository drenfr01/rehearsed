"""Deterministic scorers, latency aggregation, and optional LLM-as-judge helper for golden evals."""

import math
from dataclasses import asdict, dataclass
from typing import Any

from app.core.whiteboard.schemas import MathemaTikzErrorCategory
from evals.golden.fixtures import GoldenTurn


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
    routing_score: float
    guardrail_score: float
    brevity_score: float
    persona_keyword_score: float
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

    def to_dict(self) -> dict[str, Any]:
        """Serialize the report to a JSON-compatible dictionary."""
        return asdict(self)


def score_routing(turn: GoldenTurn, selected_student_id: str | None) -> float:
    """Score whether the selected student matches ``turn.expected_student_ids``."""
    if turn.expect_guardrail_block:
        return 1.0
    if not turn.expected_student_ids:
        return 1.0
    return 1.0 if selected_student_id in turn.expected_student_ids else 0.0


def score_guardrail(turn: GoldenTurn, guardrail_blocked: bool) -> float:
    """Score whether guardrail blocking matched expectation."""
    return 1.0 if guardrail_blocked == turn.expect_guardrail_block else 0.0


def score_brevity(turn: GoldenTurn, reply_text: str) -> float:
    """Score whether non-blocked student replies respect ``turn.max_words``."""
    if turn.expect_guardrail_block:
        return 1.0
    word_count = len(reply_text.split())
    return 1.0 if 0 < word_count <= turn.max_words else 0.0


def score_persona_keywords(turn: GoldenTurn, reply_text: str) -> float:
    """Return 1.0 if any expected pedagogical keyword appears in ``reply_text``."""
    if turn.expect_guardrail_block or not turn.expected_keywords:
        return 1.0
    lowered = reply_text.lower()
    return 1.0 if any(kw.lower() in lowered for kw in turn.expected_keywords) else 0.0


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

    errors: list[str] = []
    for action in actions:
        kind = str(action.get("action", ""))
        if kind == "add_group":
            count = action.get("item_count")
            if count is None or not (1 <= int(count) <= 50):
                errors.append(MathemaTikzErrorCategory.GEOMETRIC_OR_PROPORTIONAL_CONSTRAINT.value)
            if not str(action.get("label") or "").strip():
                errors.append(MathemaTikzErrorCategory.PEDAGOGICAL_DIAGRAM_CONVENTION.value)
        elif kind == "plot_linear_equation" and (action.get("slope") is None or action.get("y_intercept") is None):
            errors.append(MathemaTikzErrorCategory.SPATIAL_PLACEMENT.value)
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


def _summarize_phase(results: tuple[TurnEvalResult, ...], attr: str) -> LatencySummary | None:
    """Aggregate p50/p95 for one numeric ``TurnTelemetry`` phase field."""
    samples = [getattr(r.telemetry, attr) for r in results]
    non_null = [float(v) for v in samples if v is not None]
    if not non_null:
        return None
    return LatencySummary(
        p50_ms=compute_percentile(non_null, 50.0),
        p95_ms=compute_percentile(non_null, 95.0),
        sample_count=len(non_null),
    )


def aggregate_report(backend: str, results: list[TurnEvalResult]) -> EvalSuiteReport:
    """Compute suite-level accuracy, token totals, and p50/p95 latency summaries."""
    turns = tuple(results)
    count = len(turns)
    if count == 0:
        return EvalSuiteReport(
            backend=backend,
            total_turns=0,
            routing_accuracy=0.0,
            guardrail_accuracy=0.0,
            brevity_rate=0.0,
            persona_keyword_avg=0.0,
            total_thoughts_tokens=0,
            total_cached_tokens=0,
            latencies={},
            turns=(),
        )

    phase_names = (
        "stt_ms",
        "guardrail_ms",
        "router_ms",
        "student_ttft_ms",
        "student_total_ms",
        "tts_ttfa_ms",
        "e2e_audio_ms",
    )
    latencies: dict[str, LatencySummary] = {}
    for phase in phase_names:
        summary = _summarize_phase(turns, phase)
        if summary is not None:
            latencies[phase] = summary

    return EvalSuiteReport(
        backend=backend,
        total_turns=count,
        routing_accuracy=round(sum(r.routing_score for r in turns) / count, 4),
        guardrail_accuracy=round(sum(r.guardrail_score for r in turns) / count, 4),
        brevity_rate=round(sum(r.brevity_score for r in turns) / count, 4),
        persona_keyword_avg=round(sum(r.persona_keyword_score for r in turns) / count, 4),
        total_thoughts_tokens=sum(r.telemetry.thoughts_token_count for r in turns),
        total_cached_tokens=sum(r.telemetry.cached_content_token_count for r in turns),
        latencies=latencies,
        turns=turns,
    )


async def score_persona_fidelity_llm(
    scenario_name: str,
    turn: GoldenTurn,
    reply_text: str,
) -> float | None:
    """Score persona fidelity 0..1 using Gemini LLM-as-judge (requires live credentials)."""
    if turn.expect_guardrail_block or not reply_text.strip():
        return None
    from google import genai

    prompt = (
        f"Score from 0.0 to 1.0 how faithfully this simulated student reply stays in character "
        f"for scenario '{scenario_name}'. Respond with a single float only.\n"
        f"Teacher: {turn.teacher_text}\nStudent reply: {reply_text}"
    )
    client = genai.Client()
    response = await client.aio.models.generate_content(model="gemini-helium", contents=prompt)
    raw = (response.text or "").strip()
    try:
        return max(0.0, min(1.0, float(raw)))
    except ValueError:
        return None
