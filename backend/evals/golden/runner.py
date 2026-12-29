"""Async runner executing golden pedagogical evaluations against dry-run or LangGraph backends."""

import time
import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from app.schemas.chat import ChatResponse, Message
from app.services.gemini_text_to_speech import GeminiTextToSpeech
from evals.golden.fixtures import GOLDEN_SCENARIOS, GoldenScenarioFixture, GoldenTurn, load_seed_personas
from evals.golden.scoring import (
    EvalSuiteReport,
    JudgeRequest,
    TurnEvalResult,
    TurnTelemetry,
    aggregate_report,
    create_judge_client,
    score_brevity,
    score_guardrail,
    score_persona_fidelity_llm,
    score_persona_keywords,
    score_routing,
)

_EVAL_USER_ID = "eval-runner"


class EvalBackend(StrEnum):
    """Supported golden evaluation backend adapters."""

    DRY_RUN = "dry-run"
    LANGGRAPH = "langgraph"


@dataclass(frozen=True, slots=True)
class BackendTurnOutput:
    """Normalized turn output produced by an evaluation backend adapter."""

    selected_student_id: str | None
    reply_text: str
    guardrail_blocked: bool
    telemetry: TurnTelemetry


class LangGraphClient(Protocol):
    """Structural contract matching ``LangGraphAgent`` turn execution methods."""

    async def get_response(
        self,
        messages: list[Message],
        session_id: str,
        user_id: str,
        scenario_id: int,
        tts_service: GeminiTextToSpeech,
    ) -> ChatResponse:
        """Run the initial turn of a new session."""
        ...

    async def get_resumption_response(
        self,
        resumption_text: str,
        session_id: str,
        user_id: str,
        scenario_id: int,
        tts_service: GeminiTextToSpeech,
    ) -> ChatResponse:
        """Resume an existing session for follow-up turns."""
        ...


class EvalBackendAdapter(Protocol):
    """Protocol implemented by evaluation backends (dry-run, LangGraph, ADK)."""

    async def run_scenario(self, fixture: GoldenScenarioFixture) -> list[BackendTurnOutput]:
        """Execute all turns of ``fixture`` and return normalized outputs in order."""
        ...


class _NoOpTtsService(GeminiTextToSpeech):
    """No-op TTS stub isolating orchestration and LLM latency from Cloud TTS."""

    async def synthesize_async(
        self,
        prompt: str,
        text: str,
        voice_name: str,
        model_name: str | None = None,
    ) -> bytes:
        """Return empty bytes without invoking Cloud Text-to-Speech."""
        return b""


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


def _extract_langgraph_output(
    response: ChatResponse,
    prev_student_count: int,
    elapsed_ms: float,
) -> BackendTurnOutput:
    """Extract turn output by checking whether ``student_responses`` grew this turn."""
    if len(response.student_responses) > prev_student_count:
        last_student = response.student_responses[-1]
        return BackendTurnOutput(
            selected_student_id=last_student.student_details.id,
            reply_text=last_student.student_response,
            guardrail_blocked=False,
            telemetry=TurnTelemetry(student_total_ms=elapsed_ms),
        )
    return BackendTurnOutput(
        selected_student_id=None,
        reply_text="",
        guardrail_blocked=True,
        telemetry=TurnTelemetry(student_total_ms=elapsed_ms),
    )


class DryRunAdapter:
    """Deterministic offline adapter for CI and local harness checks."""

    async def run_scenario(self, fixture: GoldenScenarioFixture) -> list[BackendTurnOutput]:
        """Return scripted offline outputs for every turn in ``fixture``."""
        outputs: list[BackendTurnOutput] = []
        for turn in fixture.turns:
            student_id, reply_text, blocked = _DRY_RUN_REPLIES[turn.turn_id]
            telemetry = TurnTelemetry(
                guardrail_ms=12.0,
                router_ms=0.0 if turn.target_agent_id else 4.5,
                student_ttft_ms=0.0 if blocked else 18.0,
                student_total_ms=12.0 if blocked else 42.0,
            )
            outputs.append(
                BackendTurnOutput(
                    selected_student_id=student_id,
                    reply_text=reply_text,
                    guardrail_blocked=blocked,
                    telemetry=telemetry,
                )
            )
        return outputs


class LangGraphAdapter:
    """Adapter running golden scenarios against ``LangGraphAgent`` with a no-op TTS stub."""

    def __init__(
        self,
        *,
        agent: LangGraphClient | None = None,
        scenario_ids: dict[str, int] | None = None,
        tts_service: GeminiTextToSpeech | None = None,
    ) -> None:
        """Initialize the adapter with optional injected dependencies for testing."""
        self._agent = agent
        self._scenario_ids = dict(scenario_ids) if scenario_ids is not None else None
        self._tts_service: GeminiTextToSpeech = tts_service if tts_service is not None else _NoOpTtsService()

    async def _get_agent(self) -> LangGraphClient:
        """Lazily construct the default ``LangGraphAgent`` when none was injected."""
        if self._agent is None:
            from app.core.langgraph.graph_entry import LangGraphAgent

            self._agent = LangGraphAgent()
        return self._agent

    async def _resolve_scenario_id(self, scenario_name: str) -> int:
        """Look up the DB ID for a seeded global scenario name."""
        if self._scenario_ids is None:
            from app.services.database import database_service

            async with database_service.unit_of_work() as uow:
                scenarios = await uow.scenarios.get_global_scenarios()
            self._scenario_ids = {s.name: s.id for s in scenarios if s.id is not None}
        scenario_id = self._scenario_ids.get(scenario_name)
        if scenario_id is None:
            raise ValueError(f"Seeded global scenario '{scenario_name}' not found")
        return scenario_id

    async def _execute_turn(
        self,
        agent: LangGraphClient,
        session_id: str,
        scenario_id: int,
        turn: GoldenTurn,
        *,
        is_first_turn: bool,
    ) -> ChatResponse:
        """Invoke ``get_response`` on turn 0 and ``get_resumption_response`` thereafter."""
        if is_first_turn:
            return await agent.get_response(
                messages=[Message(role="user", content=turn.teacher_text)],
                session_id=session_id,
                user_id=_EVAL_USER_ID,
                scenario_id=scenario_id,
                tts_service=self._tts_service,
            )
        return await agent.get_resumption_response(
            resumption_text=turn.teacher_text,
            session_id=session_id,
            user_id=_EVAL_USER_ID,
            scenario_id=scenario_id,
            tts_service=self._tts_service,
        )

    async def run_scenario(self, fixture: GoldenScenarioFixture) -> list[BackendTurnOutput]:
        """Run all scripted turns in ``fixture`` within a single fresh session."""
        agent = await self._get_agent()
        scenario_id = await self._resolve_scenario_id(fixture.scenario_name)
        session_id = f"eval-{uuid.uuid4()}"
        prev_student_count = 0
        outputs: list[BackendTurnOutput] = []
        for idx, turn in enumerate(fixture.turns):
            start = time.perf_counter()
            response = await self._execute_turn(
                agent,
                session_id,
                scenario_id,
                turn,
                is_first_turn=(idx == 0),
            )
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
            output = _extract_langgraph_output(response, prev_student_count, elapsed_ms)
            prev_student_count = len(response.student_responses)
            outputs.append(output)
        return outputs


def _build_default_adapter(backend: EvalBackend) -> EvalBackendAdapter:
    """Instantiate the default adapter for ``backend``."""
    if backend is EvalBackend.DRY_RUN:
        return DryRunAdapter()
    return LangGraphAdapter()


async def _score_turn(
    fixture: GoldenScenarioFixture,
    turn: GoldenTurn,
    output: BackendTurnOutput,
    *,
    judge_client: Any | None,
    personas: dict[str, str],
) -> TurnEvalResult:
    """Convert a backend turn output into a scored ``TurnEvalResult``."""
    judge_score = None
    if judge_client is not None:
        persona = personas.get(output.selected_student_id or "", "")
        request = JudgeRequest(
            scenario_name=fixture.scenario_name,
            turn=turn,
            reply_text=output.reply_text,
            selected_student_id=output.selected_student_id,
            student_persona=persona,
        )
        judge_score = await score_persona_fidelity_llm(request, client=judge_client)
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


async def run_golden_evals(
    backend: EvalBackend | str = EvalBackend.DRY_RUN,
    *,
    use_judge: bool = False,
    adapter: EvalBackendAdapter | None = None,
    judge_client: Any | None = None,
) -> EvalSuiteReport:
    """Execute the full golden evaluation suite and return an aggregated report."""
    resolved_backend = EvalBackend(backend)
    active_adapter = adapter if adapter is not None else _build_default_adapter(resolved_backend)
    active_judge_client = judge_client if (use_judge and judge_client is not None) else None
    if use_judge and active_judge_client is None:
        active_judge_client = create_judge_client()
    personas = load_seed_personas() if active_judge_client is not None else {}

    results: list[TurnEvalResult] = []
    for fixture in GOLDEN_SCENARIOS:
        outputs = await active_adapter.run_scenario(fixture)
        for turn, output in zip(fixture.turns, outputs, strict=True):
            results.append(
                await _score_turn(
                    fixture,
                    turn,
                    output,
                    judge_client=active_judge_client,
                    personas=personas,
                )
            )
    return aggregate_report(resolved_backend.value, results)
