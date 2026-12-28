"""Unit tests for the ``NON_BLOCKING`` ADK Live whiteboard tool."""

import uuid

import pytest
from google.genai import types
from sqlalchemy.ext.asyncio import AsyncSession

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
async def test_draw_on_whiteboard_commits_atomically_and_rejects_invalid_params(
    db_session: AsyncSession,
    test_user: User,
    test_scenario: Scenario,
) -> None:
    """Valid tool call commits to ``public.whiteboard_*``; invalid call returns rejected status."""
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

    bad = await tool.func(action="add_group", item_count=999)
    assert bad["status"] == "rejected"
