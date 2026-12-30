"""Unit and integration tests for the ``NON_BLOCKING`` ADK Live whiteboard tool."""

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator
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
from app.core.adk.live_whiteboard import (
    LiveWhiteboardToolDeps,
    NonBlockingFunctionTool,
    build_live_whiteboard_tool,
)
from app.models.scenario import Scenario
from app.models.simulation import OrchestratorBackend, SimulationMode, SimulationSession
from app.models.user import User
from app.services.database import database_service
from app.services.database.uow import UnitOfWork


@pytest.mark.unit
def test_non_blocking_function_tool_sets_declaration_behavior() -> None:
    """Tool declaration passed to Gemini Live must use ``Behavior.NON_BLOCKING``."""

    async def _sample_tool(action: str) -> dict[str, str]:
        """Sample doc."""
        return {"action": action}

    tool = NonBlockingFunctionTool(_sample_tool)
    declaration = tool._get_declaration()
    assert declaration is not None
    assert declaration.name == "_sample_tool"
    assert declaration.behavior == types.Behavior.NON_BLOCKING


@pytest.mark.integration
async def test_draw_on_whiteboard_commits_links_and_rejects_missing_targets(
    db_session: AsyncSession,
    test_user: User,
    test_scenario: Scenario,
) -> None:
    """Valid tool calls commit & link color; invalid params or missing targets are rejected."""
    assert test_user.id is not None and test_scenario.id is not None
    uow = UnitOfWork(db_session)
    run_id = f"live-wb-{uuid.uuid4().hex[:8]}"
    await uow.simulation_sessions.create_run(
        SimulationSession(
            id=run_id,
            user_id=test_user.id,
            scenario_id=test_scenario.id,
            mode=SimulationMode.ONE_ON_ONE,
            orchestrator_backend=OrchestratorBackend.ADK,
            research_subject_id="subj_live_wb",
            app_version="test",
            prompt_template_version="v1",
        )
    )
    await uow.simulation_sessions.init_whiteboard_state(run_id, {"elements": [], "freehand_strokes": []})
    await db_session.commit()

    emitted: list[dict] = []

    async def _capture(payload: dict) -> None:
        emitted.append(payload)

    tool = build_live_whiteboard_tool(
        LiveWhiteboardToolDeps(
            run_id=run_id,
            student_id="student_maya",
            database_service=database_service,
            on_board_updated=_capture,
        )
    )
    decl = tool._get_declaration()
    assert decl is not None and decl.behavior == types.Behavior.NON_BLOCKING

    res = await tool.func(action="add_group", element_id="el_t1", label="Tank 1", item_count=3)
    assert res["status"] == "ok"
    assert res["board_version"] == 1
    assert len(emitted) == 1
    assert emitted[0]["type"] == "whiteboard_update"
    assert emitted[0]["elements"][0]["created_by"] == "student_maya"

    # link_color supports color and linked_concept parameters
    linked = await tool.func(
        action="link_color",
        element_id="el_t1",
        color="#0d9488",
        linked_concept="3 fish per tank",
    )
    assert linked["status"] == "ok"
    assert linked["board_version"] == 2
    assert emitted[-1]["elements"][0]["params"]["linked_concept"] == "3 fish per tank"

    # Out-of-bounds parameter rejected by Pydantic
    bad_bounds = await tool.func(action="add_group", item_count=999)
    assert bad_bounds["status"] == "rejected"

    # Empty equal_groups (item_count=0) and new primitives succeed via Live tool
    empty = await tool.func(action="add_group", element_id="el_empty", label="Empty Tank", item_count=0)
    assert empty["status"] == "ok"
    assert emitted[-1]["elements"][-1]["params"]["item_count"] == 0

    box = await tool.func(action="add_box", element_id="el_box", label="Blank Box")
    assert box["status"] == "ok"
    assert emitted[-1]["elements"][-1]["kind"] == "box"

    note = await tool.func(action="add_text_note", element_id="el_note", label="Rule", text="12 / 4 = 3")
    assert note["status"] == "ok"
    assert emitted[-1]["elements"][-1]["params"]["text"] == "12 / 4 = 3"

    arr = await tool.func(action="add_array", element_id="el_arr", label="Grid", rows=3, cols=4)
    assert arr["status"] == "ok"
    assert emitted[-1]["elements"][-1]["params"]["rows"] == 3

    nline = await tool.func(
        action="add_number_line",
        element_id="el_nl",
        label="Line",
        min_value=0.0,
        max_value=12.0,
        marked_values=[3.0, 6.0, 9.0],
    )
    assert nline["status"] == "ok"
    assert emitted[-1]["elements"][-1]["params"]["marked_values"] == [3.0, 6.0, 9.0]

    # Unknown target element_id rejected by shared Tier-1 validator without incrementing version
    missing_target = await tool.func(action="erase", element_id="el_does_not_exist")
    assert missing_target["status"] == "rejected"
    assert "unknown target" in missing_target["error"]
    assert len(emitted) == 7


@pytest.mark.integration
async def test_live_orchestrator_attaches_non_blocking_tool_and_multiplexes_updates(
    db_session: AsyncSession,
    test_user: User,
    test_scenario: Scenario,
) -> None:
    """``open_live_stream`` registers ``NON_BLOCKING`` tool and yields tool-emitted board frames."""
    assert test_user.id is not None and test_scenario.id is not None
    uow = UnitOfWork(db_session)
    run_id = f"live-orch-wb-{uuid.uuid4().hex[:8]}"
    await uow.simulation_sessions.create_run(
        SimulationSession(
            id=run_id,
            user_id=test_user.id,
            scenario_id=test_scenario.id,
            mode=SimulationMode.ONE_ON_ONE,
            orchestrator_backend=OrchestratorBackend.ADK,
            research_subject_id="subj_live_orch",
            app_version="test",
            prompt_template_version="v1",
        )
    )
    await uow.simulation_sessions.init_whiteboard_state(run_id, {"elements": [], "freehand_strokes": []})
    await db_session.commit()

    captured_declarations: list[types.FunctionDeclaration] = []

    class _ToolCallingConn(BaseLlmConnection):
        def __init__(self) -> None:
            self._step = 0

        async def send_history(self, history: list[types.Content]) -> None:
            del history

        async def send_content(self, content: types.Content) -> None:
            del content

        async def send_realtime(self, input) -> None:
            del input

        async def receive(self) -> AsyncIterator[LlmResponse]:
            if self._step > 0:
                return
            self._step += 1
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_function_call(
                            name="draw_on_whiteboard",
                            args={
                                "action": "add_group",
                                "element_id": "el_live_tool_1",
                                "label": "Live Tank",
                                "item_count": 4,
                            },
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
        ) -> AsyncIterator[LlmResponse]:
            del llm_request, stream
            if False:
                yield LlmResponse()

        @contextlib.asynccontextmanager
        async def connect(self, llm_request: LlmRequest) -> AsyncIterator[BaseLlmConnection]:
            for tool in (llm_request.config.tools or []) if llm_request.config else []:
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
        user_id=test_user.id,
        research_subject_id="subj_live_orch",
        scenario_id=test_scenario.id,
        scenario_name="Fish Tank",
        agent_id="agent-maya",
        agent_name="Maya",
        system_prompt="You are Maya.",
        voice_name="Aoede",
        initial_prompt="Introduce yourself.",
        whiteboard_enabled=True,
        representation_rules="Label every group.",
    )
    queue = LiveRequestQueue()
    queue.close()

    frames = [frame async for frame in orchestrator.open_live_stream(spec, queue)]
    assert any(
        fn.name == "draw_on_whiteboard" and fn.behavior == types.Behavior.NON_BLOCKING for fn in captured_declarations
    )
    wb_frames = [
        f.json_payload for f in frames if f.json_payload and f.json_payload.get("type") == "whiteboard_update"
    ]
    assert len(wb_frames) == 1
    assert wb_frames[0]["board_version"] == 1
    assert wb_frames[0]["elements"][0]["id"] == "el_live_tool_1"
