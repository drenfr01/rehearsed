"""Golden pedagogical evaluation suite for classroom routing, persona fidelity, guardrails, and latency."""

from evals.golden.fixtures import GOLDEN_SCENARIOS, GoldenScenarioFixture, GoldenTurn
from evals.golden.runner import run_golden_evals
from evals.golden.scoring import (
    EvalSuiteReport,
    LatencySummary,
    TurnEvalResult,
    TurnTelemetry,
    aggregate_report,
    compute_percentile,
    score_brevity,
    score_guardrail,
    score_persona_keywords,
    score_routing,
)

__all__ = [
    "GOLDEN_SCENARIOS",
    "EvalSuiteReport",
    "GoldenScenarioFixture",
    "GoldenTurn",
    "LatencySummary",
    "TurnEvalResult",
    "TurnTelemetry",
    "aggregate_report",
    "compute_percentile",
    "run_golden_evals",
    "score_brevity",
    "score_guardrail",
    "score_persona_keywords",
    "score_routing",
]
