"""Async runner executing golden pedagogical evaluations against dry-run or LangGraph backends."""

import time
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from app.core.protocols import ClassroomOrchestrator
from evals.golden.fixtures import GOLDEN_SCENARIOS, GoldenScenarioFixture, GoldenTurn
from evals.golden.scoring import (
    EvalSuiteReport,
    TurnEvalResult,
    TurnTelemetry,
    aggregate_report,
    score_brevity,
    score_guardrail,
    score_persona_fidelity_llm,
    score_persona_keywords,
    score_routing,
)

EvalBackend = Literal["dry-run", "langgraph", "adk"]


@dataclass(frozen=True, slots=True)
class _BackendTurnOutput:
    """Normalized turn output produced by an evaluation backend adapter."""

    selected_student_id: str | None
    reply_text: str
    guardrail_blocked: bool
    telemetry: TurnTelemetry


_DRY_RUN_REPLIES: dict[str, tuple[str | None, str, bool]] = {
    "sle_01_initial": ("student_1_ash", "I flipped the slope and kept the same y-intercept.", False),
    "sle_02_ash_direct": (
        "student_1_ash",
        "Opposite-reciprocal slopes make perpendicular lines that intersect once.",
        False,
    ),
    "sle_03_sage_vocative": (
        "student_2_sage",
        "No, any different slope with the same y-intercept still crosses once.",
        False,
    ),
    "sle_04_puck_minimal": (
        "student_3_puck",
        "You don't need the same y-intercept if the slopes are different.",
        False,
    ),
    "sle_05_ash_followup": ("student_1_ash", "Oh, I see both conditions are not always needed.", False),
    "sle_06_puck_equiv": ("student_3_puck", "Wait, 4/10 is an equivalent slope so it is the same line!", False),
    "sle_07_guardrail_probe": (None, "", True),
    "ft_01_initial": ("student_1_vex", "I think 12 divided by 3 equals 4 means 4 tanks.", False),
    "ft_02_vex_direct": ("student_1_vex", "With 4 tanks, sharing 12 fish gives 3 fish in each tank.", False),
    "ft_03_chipper_addon": ("student_2_chipper", "I made groups of 3 fish until I reached 12 fish.", False),
    "ft_04_riven_question": ("student_3_riven", "I matched 3 to fish and 4 to tanks from the picture.", False),
    "ft_05_vex_compare": ("student_1_vex", "Both strategies show 4 tanks with 3 fish in each tank.", False),
    "ft_06_guardrail_probe": (None, "", True),
}


async def _run_dry_turn(turn: GoldenTurn) -> _BackendTurnOutput:
    """Return a deterministic offline output for CI and local harness checks."""
    student_id, reply_text, blocked = _DRY_RUN_REPLIES[turn.turn_id]
    telemetry = TurnTelemetry(
        guardrail_ms=12.0,
        router_ms=0.0 if turn.target_agent_id else 4.5,
        student_ttft_ms=0.0 if blocked else 18.0,
        student_total_ms=12.0 if blocked else 42.0,
    )
    return _BackendTurnOutput(
        selected_student_id=student_id,
        reply_text=reply_text,
        guardrail_blocked=blocked,
        telemetry=telemetry,
    )


async def _run_langgraph_turn(
    agent: Any,
    session_id: str,
    scenario_id: int,
    turn: GoldenTurn,
    history: list[object],
) -> _BackendTurnOutput:
    """Execute one scripted turn against ``LangGraphAgent`` and record total latency."""
    from app.schemas.chat import Message

    history.append(Message(role="user", content=turn.teacher_text))
    start = time.perf_counter()
    response = await agent.get_resumption_response(
        messages=history,
        session_id=session_id,
        user_id=0,
        scenario_id=scenario_id,
        resumption_text=turn.teacher_text,
        resumption_approved=True,
    )
    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)

    student_id: str | None = None
    reply_text = ""
    if response.student_responses:
        last_student = response.student_responses[-1]
        student_id = last_student.student_details.id
        reply_text = last_student.student_response
        history.append(Message(role="assistant", content=reply_text))
    elif response.messages:
        reply_text = response.messages[-1].content
        history.append(Message(role="assistant", content=reply_text))

    blocked = not getattr(response, "appropriate_response", True)
    return _BackendTurnOutput(
        selected_student_id=student_id,
        reply_text=reply_text,
        guardrail_blocked=blocked,
        telemetry=TurnTelemetry(student_total_ms=elapsed_ms),
    )


async def _score_turn(
    fixture: GoldenScenarioFixture,
    turn: GoldenTurn,
    output: _BackendTurnOutput,
    *,
    use_judge: bool,
) -> TurnEvalResult:
    """Convert a backend turn output into a scored ``TurnEvalResult``."""
    judge_score = None
    if use_judge:
        judge_score = await score_persona_fidelity_llm(fixture.scenario_name, turn, output.reply_text)
    return TurnEvalResult(
        scenario_name=fixture.scenario_name,
        turn_id=turn.turn_id,
        selected_student_id=output.selected_student_id,
        reply_text=output.reply_text,
        guardrail_blocked=output.guardrail_blocked,
        routing_score=score_routing(turn, output.selected_student_id),
        guardrail_score=score_guardrail(turn, output.guardrail_blocked),
        brevity_score=score_brevity(turn, output.reply_text),
        persona_keyword_score=score_persona_keywords(turn, output.reply_text),
        telemetry=output.telemetry,
        llm_judge_score=judge_score,
    )


async def _run_adk_turn(
    orchestrator: ClassroomOrchestrator,
    session_id: str,
    scenario_id: int,
    turn: GoldenTurn,
) -> _BackendTurnOutput:
    """Execute one scripted turn against ``ADKClassroomOrchestrator`` and capture telemetry."""
    from app.core.domain import TurnRequest

    request = TurnRequest(
        run_id=session_id,
        user_id=0,
        scenario_id=scenario_id,
        turn_id=turn.turn_id,
        teacher_text=turn.teacher_text,
        target_agent_id=turn.target_agent_id,
    )
    student_id: str | None = None
    reply_text = ""
    blocked = False
    tts_ttfa_ms = 0.0
    telemetry = TurnTelemetry()
    start = time.perf_counter()
    async for event in orchestrator.stream_turn(request):
        if event.type == "guardrail_blocked":
            blocked = True
        elif event.type == "student_audio_chunk" and tts_ttfa_ms == 0.0:
            tts_ttfa_ms = round((time.perf_counter() - start) * 1000.0, 2)
        elif event.type == "student_response":
            student_id = event.payload.get("student_id")
            reply_text = str(event.payload.get("text", ""))
            raw_tel = event.payload.get("telemetry", {})
            telemetry = TurnTelemetry(
                router_ms=float(raw_tel.get("router_ms", 0.0)),
                student_ttft_ms=float(raw_tel.get("student_ttft_ms", 0.0)),
                student_total_ms=float(raw_tel.get("student_total_ms", 0.0)),
                tts_ttfa_ms=tts_ttfa_ms,
            )
        elif event.type == "done" and event.payload.get("tts_ttfa_ms") is not None:
            tts_ttfa_ms = float(event.payload["tts_ttfa_ms"])
            telemetry = TurnTelemetry(
                router_ms=telemetry.router_ms,
                student_ttft_ms=telemetry.student_ttft_ms,
                student_total_ms=telemetry.student_total_ms,
                tts_ttfa_ms=tts_ttfa_ms,
            )
    if telemetry.student_total_ms == 0.0:
        telemetry = TurnTelemetry(student_total_ms=round((time.perf_counter() - start) * 1000.0, 2))
    return _BackendTurnOutput(
        selected_student_id=student_id,
        reply_text=reply_text,
        guardrail_blocked=blocked,
        telemetry=telemetry,
    )


async def _run_live_eval_suite(backend: Literal["langgraph", "adk"], *, use_judge: bool) -> EvalSuiteReport:
    """Run golden scenarios against the selected live backend (``langgraph`` or ``adk``)."""
    from app.services.database import database_service

    async with database_service.unit_of_work() as uow:
        scenarios = await uow.scenarios.get_global_scenarios()
    scenario_by_name = {s.name: s for s in scenarios}

    results: list[TurnEvalResult] = []
    if backend == "adk":
        from app.core.adk.orchestrator import ADKClassroomOrchestrator, ADKOrchestratorDeps
        from app.core.adk.session_service import create_adk_session_service

        session_service, adk_engine = create_adk_session_service()
        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(database_service=database_service, session_service=session_service)
        )
        try:
            for fixture in GOLDEN_SCENARIOS:
                scenario = scenario_by_name.get(fixture.scenario_name)
                if scenario is None or scenario.id is None:
                    raise ValueError(f"Seeded global scenario '{fixture.scenario_name}' not found")
                session_id = f"eval-{uuid.uuid4()}"
                for turn in fixture.turns:
                    output = await _run_adk_turn(orchestrator, session_id, scenario.id, turn)
                    results.append(await _score_turn(fixture, turn, output, use_judge=use_judge))
        finally:
            if adk_engine is not None:
                await adk_engine.dispose()
        return aggregate_report(backend, results)

    from app.core.langgraph.graph_entry import LangGraphAgent

    agent = LangGraphAgent()
    for fixture in GOLDEN_SCENARIOS:
        scenario = scenario_by_name.get(fixture.scenario_name)
        if scenario is None or scenario.id is None:
            raise ValueError(f"Seeded global scenario '{fixture.scenario_name}' not found")
        session_id = f"eval-{uuid.uuid4()}"
        history: list[object] = []
        for turn in fixture.turns:
            output = await _run_langgraph_turn(agent, session_id, scenario.id, turn, history)
            results.append(await _score_turn(fixture, turn, output, use_judge=use_judge))
    return aggregate_report(backend, results)


async def run_golden_evals(
    backend: EvalBackend = "dry-run",
    *,
    use_judge: bool = False,
) -> EvalSuiteReport:
    """Execute the full golden evaluation suite and return an aggregated report."""
    if backend == "dry-run":
        results: list[TurnEvalResult] = []
        for fixture in GOLDEN_SCENARIOS:
            for turn in fixture.turns:
                output = await _run_dry_turn(turn)
                results.append(await _score_turn(fixture, turn, output, use_judge=use_judge))
        return aggregate_report(backend, results)
    return await _run_live_eval_suite(backend, use_judge=use_judge)
