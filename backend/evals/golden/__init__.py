"""Golden pedagogical evaluation suite for classroom routing, persona fidelity, guardrails, and latency."""

from evals.golden.fixtures import GOLDEN_SCENARIOS, GoldenScenarioFixture, GoldenTurn, load_seed_personas
from evals.golden.runner import (
    ADKAdapter,
    BackendTurnOutput,
    DryRunAdapter,
    EvalBackend,
    EvalBackendAdapter,
    LangGraphAdapter,
    run_golden_evals,
)
from evals.golden.scoring import (
    EvalSuiteReport,
    JudgeRequest,
    LatencySummary,
    TurnEvalResult,
    TurnTelemetry,
    aggregate_report,
    compute_percentile,
    create_judge_client,
    score_brevity,
    score_guardrail,
    score_persona_fidelity_llm,
    score_persona_keywords,
    score_routing,
)

__all__ = [
    "GOLDEN_SCENARIOS",
    "ADKAdapter",
    "BackendTurnOutput",
    "DryRunAdapter",
    "EvalBackend",
    "EvalBackendAdapter",
    "EvalSuiteReport",
    "GoldenScenarioFixture",
    "GoldenTurn",
    "JudgeRequest",
    "LangGraphAdapter",
    "LatencySummary",
    "TurnEvalResult",
    "TurnTelemetry",
    "aggregate_report",
    "compute_percentile",
    "create_judge_client",
    "load_seed_personas",
    "run_golden_evals",
    "score_brevity",
    "score_guardrail",
    "score_persona_fidelity_llm",
    "score_persona_keywords",
    "score_routing",
]
