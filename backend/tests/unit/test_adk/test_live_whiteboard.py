"""Unit and integration tests for blocking ADK Live whiteboard tools."""

import asyncio
import contextlib
import uuid
from collections.abc import AsyncGenerator
from types import SimpleNamespace

import pytest
from google.adk.agents import LiveRequestQueue
from google.adk.models.base_llm import BaseLlm
from google.adk.models.base_llm_connection import BaseLlmConnection
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.sessions import InMemorySessionService
from google.genai import types
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.adk.live_orchestrator import ADKLiveOrchestrator, LiveSessionSpec
from app.core.adk.live_whiteboard import LiveWhiteboardToolDeps, build_live_whiteboard_tools
from app.models.agent_llm_config import ThinkingLevel
from app.models.scenario import Scenario
from app.models.simulation import OrchestratorBackend, SimulationMode, SimulationSession
from app.models.user import User
from app.services.database import database_service
from app.services.database.uow import UnitOfWork

EXPECTED_TOOL_NAMES = {
    "draw_equal_groups",
    "add_boxes",
    "add_text_note",
    "plot_linear_equation",
    "add_array",
    "add_number_line",
    "draw_sketch",
    "update_sketch",
    "update_whiteboard_element",
    "annotate_whiteboard_element",
    "erase_whiteboard_element",
    "clear_whiteboard",
}


async def _seed_live_run(
    db_session: AsyncSession,
    test_user: User,
    test_scenario: Scenario,
    prefix: str,
) -> str:
    """Create a 1-on-1 SimulationSession with an empty whiteboard state."""
    assert test_user.id is not None and test_scenario.id is not None
    uow = UnitOfWork(db_session)
    run_id = f"{prefix}-{uuid.uuid4().hex[:8]}"
    await uow.simulation_sessions.create_run(
        SimulationSession(
            id=run_id,
            user_id=test_user.id,
            scenario_id=test_scenario.id,
            mode=SimulationMode.ONE_ON_ONE,
            orchestrator_backend=OrchestratorBackend.ADK,
            research_subject_id=f"subj_{prefix}",
            app_version="test",
            prompt_template_version="v1",
        )
    )
    await uow.simulation_sessions.init_whiteboard_state(run_id, {"elements": [], "freehand_strokes": []})
    await db_session.commit()
    return run_id


@pytest.mark.unit
def test_build_live_whiteboard_tools_exposes_focused_blocking_declarations() -> None:
    """Live whiteboard tools must be split, strictly typed, and blocking (not NON_BLOCKING)."""

    async def _noop(_payload: dict) -> None:
        return

    tools = build_live_whiteboard_tools(
        LiveWhiteboardToolDeps(
            run_id="run-decl-test",
            student_id="student_maya",
            database_service=database_service,
            on_board_updated=_noop,
        )
    )
    declarations = [tool._get_declaration() for tool in tools]
    assert all(decl is not None for decl in declarations)
    names = {decl.name for decl in declarations if decl is not None}
    assert names == EXPECTED_TOOL_NAMES
    assert all(decl.behavior != types.Behavior.NON_BLOCKING for decl in declarations if decl is not None)


@pytest.mark.integration
async def test_live_whiteboard_tools_draw_batch_ordered_mutate_and_reject_invalid(
    db_session: AsyncSession,
    test_user: User,
    test_scenario: Scenario,
) -> None:
    """Focused tools commit ordered batches, clear erase focus, and reject invalid inputs."""
    run_id = await _seed_live_run(db_session, test_user, test_scenario, "live-wb")
    emitted: list[dict] = []

    async def _capture(payload: dict) -> None:
        emitted.append(payload)

    tools = build_live_whiteboard_tools(
        LiveWhiteboardToolDeps(
            run_id=run_id,
            student_id="student_maya",
            database_service=database_service,
            on_board_updated=_capture,
        )
    )
    by_name = {tool.name: tool.func for tool in tools}

    # 1. Batch draw 4 empty tanks in one ordered atomic commit
    tanks = await by_name["draw_equal_groups"](group_count=4, items_per_group=0, label_prefix="Tank")
    assert tanks["status"] == "ok"
    assert tanks["board_version"] == 1
    assert [el["params"]["label"] for el in emitted[-1]["elements"]] == ["Tank 1", "Tank 2", "Tank 3", "Tank 4"]
    assert all(el["params"]["item_count"] == 0 for el in emitted[-1]["elements"])
    assert emitted[-1]["elements"][0]["created_by"] == "student_maya"
    first_tank_id = emitted[-1]["elements"][0]["id"]

    # 2. Update first tank with 3 fish and annotate/link color
    updated = await by_name["update_whiteboard_element"](element_id=first_tank_id, item_count=3)
    assert updated["status"] == "ok"
    assert emitted[-1]["elements"][0]["params"]["item_count"] == 3

    linked = await by_name["annotate_whiteboard_element"](
        element_id=first_tank_id,
        highlight=True,
        color="#0d9488",
        linked_concept="3 fish per tank",
    )
    assert linked["status"] == "ok"
    assert emitted[-1]["elements"][0]["params"]["linked_concept"] == "3 fish per tank"
    assert emitted[-1]["elements"][0]["params"]["highlighted"] is True

    # 3. Add boxes, text note, array, number line, linear equation
    boxes = await by_name["add_boxes"](count=2, label_prefix="Box")
    assert boxes["status"] == "ok"
    assert [el["params"]["label"] for el in emitted[-1]["elements"][-2:]] == ["Box 1", "Box 2"]

    note = await by_name["add_text_note"](text="12 ÷ 3 = 4", label="Equation")
    assert note["status"] == "ok"
    assert emitted[-1]["elements"][-1]["params"]["text"] == "12 ÷ 3 = 4"

    arr = await by_name["add_array"](rows=3, cols=4, label="Grid")
    assert arr["status"] == "ok"
    assert emitted[-1]["elements"][-1]["params"]["rows"] == 3

    nline = await by_name["add_number_line"](
        min_value=0.0, max_value=12.0, marked_values=[3.0, 6.0, 9.0], label="Line"
    )
    assert nline["status"] == "ok"
    assert emitted[-1]["elements"][-1]["params"]["marked_values"] == [3.0, 6.0, 9.0]

    line = await by_name["plot_linear_equation"](slope=2.0, y_intercept=1.0, label="y = 2x + 1")
    assert line["status"] == "ok"
    assert emitted[-1]["elements"][-1]["params"]["slope"] == 2.0

    # 4. Erase an element — narration must NOT claim "Teacher focused element"
    erased = await by_name["erase_whiteboard_element"](element_id=first_tank_id)
    assert erased["status"] == "ok"
    assert "Teacher focused" not in erased["narrated_board"]
    assert emitted[-1]["focused_element_id"] is None

    # 5. Rejections do not emit or increment board version
    emitted_before = len(emitted)
    assert (await by_name["draw_equal_groups"](group_count=0, items_per_group=3))["status"] == "rejected"
    assert (await by_name["draw_equal_groups"](group_count=1, items_per_group=999))["status"] == "rejected"
    assert (await by_name["add_boxes"](count=99))["status"] == "rejected"
    missing = await by_name["erase_whiteboard_element"](element_id="el_does_not_exist")
    assert missing["status"] == "rejected"
    assert "unknown target" in missing["error"]
    assert len(emitted) == emitted_before

    # 6. Clear board succeeds and leaves board empty
    cleared = await by_name["clear_whiteboard"]()
    assert cleared["status"] == "ok"
    assert emitted[-1]["elements"] == []


@pytest.mark.integration
async def test_live_whiteboard_tools_serialize_concurrent_calls(
    db_session: AsyncSession,
    test_user: User,
    test_scenario: Scenario,
) -> None:
    """Simultaneous tool calls in one Live turn serialize without losing updates."""
    run_id = await _seed_live_run(db_session, test_user, test_scenario, "live-wb-lock")
    emitted: list[dict] = []

    async def _capture(payload: dict) -> None:
        emitted.append(payload)

    tools = build_live_whiteboard_tools(
        LiveWhiteboardToolDeps(
            run_id=run_id,
            student_id="student_maya",
            database_service=database_service,
            on_board_updated=_capture,
        )
    )
    by_name = {tool.name: tool.func for tool in tools}

    results = await asyncio.gather(
        by_name["add_text_note"](text="12 ÷ 3 = 4", label="Equation"),
        by_name["draw_equal_groups"](group_count=2, items_per_group=3, label_prefix="Tank"),
        by_name["add_boxes"](count=1, label_prefix="Empty"),
    )
    assert all(r["status"] == "ok" for r in results)
    assert sorted(r["board_version"] for r in results) == [1, 2, 3]
    assert len(emitted[-1]["elements"]) == 4


@pytest.mark.integration
async def test_live_orchestrator_attaches_blocking_tools_and_upgrades_minimal_thinking(
    db_session: AsyncSession,
    test_user: User,
    test_scenario: Scenario,
) -> None:
    """``open_live_stream`` registers blocking tools, floors thinking to LOW, and multiplexes frames."""
    run_id = await _seed_live_run(db_session, test_user, test_scenario, "live-orch-wb")
    captured_declarations: list[types.FunctionDeclaration] = []
    captured_thinking_levels: list[types.ThinkingLevel | None] = []
    captured_instructions: list[str] = []

    class _ToolCallingConn(BaseLlmConnection):
        def __init__(self) -> None:
            self._step = 0

        async def send_history(self, history: list[types.Content]) -> None:
            del history

        async def send_content(self, content: types.Content) -> None:
            del content

        async def send_realtime(self, blob: types.Blob) -> None:
            del blob

        async def send_context_update(
            self,
            *,
            system_instruction: str | None = None,
            tools: types.ToolListUnion | None = None,
        ) -> None:
            del system_instruction, tools

        async def receive(self) -> AsyncGenerator[LlmResponse]:
            if self._step > 0:
                return
            self._step += 1
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_function_call(
                            name="draw_equal_groups",
                            args={"group_count": 2, "items_per_group": 3, "label_prefix": "Tank"},
                        )
                    ],
                )
            )
            await asyncio.sleep(0.05)
            yield LlmResponse(turn_complete=True)

        async def close(self) -> None:
            return

    class _ToolCallingLlm(BaseLlm):
        model: str = "gemini-live-1"
        client: object = SimpleNamespace(vertexai=False)

        async def generate_content_async(
            self,
            llm_request: LlmRequest,
            stream: bool = False,
        ) -> AsyncGenerator[LlmResponse]:
            del llm_request, stream
            if False:
                yield LlmResponse()

        @contextlib.asynccontextmanager
        async def connect(self, llm_request: LlmRequest) -> AsyncGenerator[BaseLlmConnection]:
            cfg = llm_request.config
            if cfg is not None:
                if cfg.thinking_config is not None:
                    captured_thinking_levels.append(cfg.thinking_config.thinking_level)
                if isinstance(cfg.system_instruction, str):
                    captured_instructions.append(cfg.system_instruction)
                for tool in cfg.tools or []:
                    for fn in getattr(tool, "function_declarations", None) or []:
                        captured_declarations.append(fn)
            yield _ToolCallingConn()

    orchestrator = ADKLiveOrchestrator(
        session_service=InMemorySessionService(),
        database_service=database_service,
        model_factory=lambda _model=None: _ToolCallingLlm(),
    )
    spec = LiveSessionSpec(
        run_id=run_id,
        user_id=test_user.id or 1,
        research_subject_id="subj_live_orch",
        scenario_id=test_scenario.id or 1,
        scenario_name="Fish Tank",
        agent_id="agent-maya",
        agent_name="Maya",
        system_prompt="You are Maya.",
        voice_name="Aoede",
        initial_prompt="Introduce yourself.",
        model_name="gemini-live-1",
        thinking_level=ThinkingLevel.MINIMAL,
        whiteboard_enabled=True,
        representation_rules="Label every group.",
    )
    queue = LiveRequestQueue()
    queue.close()

    frames = [frame async for frame in orchestrator.open_live_stream(spec, queue)]
    decl_names = {fn.name for fn in captured_declarations}
    assert EXPECTED_TOOL_NAMES.issubset(decl_names)
    assert all(fn.behavior != types.Behavior.NON_BLOCKING for fn in captured_declarations)
    assert captured_thinking_levels == [types.ThinkingLevel.LOW]
    assert captured_instructions and "add_text_note" in captured_instructions[0]
    assert "draw_equal_groups" in captured_instructions[0]

    wb_frames = [
        f.json_payload for f in frames if f.json_payload and f.json_payload.get("type") == "whiteboard_update"
    ]
    assert len(wb_frames) == 1
    assert wb_frames[0]["board_version"] == 1
    assert [el["params"]["label"] for el in wb_frames[0]["elements"]] == ["Tank 1", "Tank 2"]


@pytest.mark.integration
async def test_live_whiteboard_sketch_tools_compile_revise_and_fallback(
    db_session: AsyncSession,
    test_user: User,
    test_scenario: Scenario,
) -> None:
    """``draw_sketch`` and ``update_sketch`` compile via injected compiler and degrade gracefully."""
    from app.core.whiteboard import SketchCompileError, SketchCompileRequest, SketchLine, SketchRect

    class _RecordingCompiler:
        def __init__(self, *, fail: bool = False) -> None:
            self.fail = fail
            self.requests: list[SketchCompileRequest] = []

        async def compile(self, request: SketchCompileRequest) -> list[SketchRect | SketchLine]:
            self.requests.append(request)
            if self.fail:
                raise SketchCompileError("boom")
            if request.previous_intent:
                return [SketchRect(x=10, y=30, w=80, h=30), SketchLine(x1=36.7, y1=30, x2=36.7, y2=60)]
            return [SketchRect(x=10, y=30, w=80, h=30)]

    run_id = await _seed_live_run(db_session, test_user, test_scenario, "live-wb-sketch")
    emitted: list[dict] = []
    compiler = _RecordingCompiler()

    async def _capture(payload: dict) -> None:
        emitted.append(payload)

    tools = build_live_whiteboard_tools(
        LiveWhiteboardToolDeps(
            run_id=run_id,
            student_id="student_maya",
            database_service=database_service,
            on_board_updated=_capture,
            sketch_compiler=compiler,
            representation_rules="Label fractions clearly.",
        )
    )
    by_name = {tool.name: tool.func for tool in tools}

    drawn = await by_name["draw_sketch"](intent="Draw 1/3 with 3 unequal parts", label="1/3 Bar")
    assert drawn["status"] == "ok"
    assert len(emitted[-1]["elements"]) == 1
    sketch_el = emitted[-1]["elements"][0]
    assert sketch_el["kind"] == "sketch"
    assert len(sketch_el["params"]["shapes"]) == 1
    assert compiler.requests[0].representation_rules == "Label fractions clearly."

    revised = await by_name["update_sketch"](
        element_id=sketch_el["id"],
        intent="Make the 3 parts equal",
        label="Equal 1/3",
    )
    assert revised["status"] == "ok"
    assert len(emitted[-1]["elements"][0]["params"]["shapes"]) == 2
    assert emitted[-1]["elements"][0]["params"]["label"] == "Equal 1/3"
    assert compiler.requests[1].previous_intent == "Draw 1/3 with 3 unequal parts"

    # update_sketch targeting a non-sketch element must be rejected without calling compiler
    note = await by_name["add_text_note"](text="1/3", label="Note")
    assert note["status"] == "ok"
    note_id = emitted[-1]["elements"][-1]["id"]
    calls_before = len(compiler.requests)
    wrong_kind = await by_name["update_sketch"](element_id=note_id, intent="Try turning note into sketch")
    assert wrong_kind["status"] == "rejected"
    assert "not a sketch" in wrong_kind["error"]
    assert len(compiler.requests) == calls_before

    # Failing compiler degrades draw_sketch to text_note and rejects update_sketch cleanly
    failing_tools = build_live_whiteboard_tools(
        LiveWhiteboardToolDeps(
            run_id=run_id,
            student_id="student_maya",
            database_service=database_service,
            on_board_updated=_capture,
            sketch_compiler=_RecordingCompiler(fail=True),
        )
    )
    failing_by_name = {tool.name: tool.func for tool in failing_tools}
    degraded = await failing_by_name["draw_sketch"](intent="Draw 5 tallies", label="Tallies")
    assert degraded["status"] == "ok"
    assert emitted[-1]["elements"][-1]["kind"] == "text_note"
    assert emitted[-1]["fallback_triggered"] is True

    failed_update = await failing_by_name["update_sketch"](element_id=sketch_el["id"], intent="Change again")
    assert failed_update["status"] == "error"
