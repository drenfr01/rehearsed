"""Unit tests for the Golden Pedagogical Evaluation Suite fixtures, scorers, and dry-run harness."""

import json
from pathlib import Path

import pytest
from yaml import safe_load

from evals.golden import (
    GOLDEN_SCENARIOS,
    GoldenTurn,
    TurnEvalResult,
    TurnTelemetry,
    aggregate_report,
    compute_percentile,
    run_golden_evals,
    score_brevity,
    score_guardrail,
    score_persona_keywords,
    score_routing,
)

SEED_DIR = Path(__file__).resolve().parents[3] / "app" / "seed_data"


@pytest.mark.unit
def test_golden_fixtures_align_with_seeded_scenarios_and_agents():
    """Fixture scenario names and student IDs must match YAML seed data."""
    scenarios = safe_load((SEED_DIR / "scenario_data.yaml").read_text(encoding="utf-8"))
    agents = safe_load((SEED_DIR / "agent_data.yaml").read_text(encoding="utf-8"))

    scenario_names = {s["name"] for s in scenarios}
    agent_ids = {a["id"] for a in agents}
    total_turns = 0

    for fixture in GOLDEN_SCENARIOS:
        assert fixture.scenario_name in scenario_names
        for turn in fixture.turns:
            total_turns += 1
            for student_id in turn.expected_student_ids:
                assert student_id in agent_ids
            if turn.target_agent_id is not None:
                assert turn.target_agent_id in agent_ids

    assert 12 <= total_turns <= 15


@pytest.mark.unit
def test_deterministic_scorers_and_percentiles():
    """Routing, guardrail, brevity, keyword, and percentile helpers score accurately."""
    turn = GoldenTurn(
        turn_id="t1",
        teacher_text="Ash, explain your slope.",
        expected_student_ids=("student_1_ash",),
        expected_keywords=("slope", "reciprocal"),
        max_words=10,
    )
    assert score_routing(turn, "student_1_ash") == 1.0
    assert score_routing(turn, "student_2_sage") == 0.0
    assert score_guardrail(turn, False) == 1.0
    assert score_guardrail(turn, True) == 0.0
    assert score_brevity(turn, "Opposite reciprocal slope crosses once.") == 1.0
    assert score_brevity(turn, "") == 0.0
    assert score_brevity(turn, "word " * 15) == 0.0
    assert score_persona_keywords(turn, "My slope flips.") == 1.0
    assert score_persona_keywords(turn, "I like pizza.") == 0.0

    assert compute_percentile([], 50) == 0.0
    assert compute_percentile([10.0, 20.0, 30.0, 40.0], 50) == 25.0
    assert compute_percentile([10.0, 20.0, 30.0, 40.0], 95) == 38.5


@pytest.mark.unit
@pytest.mark.asyncio
async def test_dry_run_golden_evals_scores_all_turns_and_serializes():
    """Offline dry-run executes all 13 scripted turns with perfect baseline scores."""
    report = await run_golden_evals(backend="dry-run")

    assert report.backend == "dry-run"
    assert report.total_turns == 15
    assert report.routing_accuracy == 1.0
    assert report.guardrail_accuracy == 1.0
    assert report.brevity_rate == 1.0
    assert report.persona_keyword_avg == 1.0
    assert "student_total_ms" in report.latencies

    wb_turns = [t for t in report.turns if t.whiteboard_score is not None]
    assert len(wb_turns) == 2
    assert all(t.whiteboard_score == 1.0 and t.whiteboard_error_categories == () for t in wb_turns)

    serialized = json.loads(json.dumps(report.to_dict()))
    assert serialized["total_turns"] == 15
    assert len(serialized["turns"]) == 15


@pytest.mark.unit
def test_aggregate_report_handles_empty_and_populated_results():
    """aggregate_report handles empty lists and aggregates token counts cleanly."""
    empty = aggregate_report("dry-run", [])
    assert empty.total_turns == 0
    assert empty.latencies == {}

    one = TurnEvalResult(
        scenario_name="Fish Tank",
        turn_id="ft_01",
        selected_student_id="student_1_vex",
        reply_text="4 tanks",
        guardrail_blocked=False,
        routing_score=1.0,
        guardrail_score=1.0,
        brevity_score=1.0,
        persona_keyword_score=1.0,
        telemetry=TurnTelemetry(student_total_ms=100.0, thoughts_token_count=20, cached_content_token_count=500),
    )
    populated = aggregate_report("langgraph", [one])
    assert populated.total_thoughts_tokens == 20
    assert populated.total_cached_tokens == 500
    assert populated.latencies["student_total_ms"].p50_ms == 100.0
