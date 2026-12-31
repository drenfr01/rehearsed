"""Unit tests for GeminiSketchCompiler and transport-agnostic sketch resolution."""

import asyncio
import json
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from google import genai

from app.core.whiteboard import (
    MAX_SKETCHES_PER_TURN,
    SketchCompileError,
    SketchCompileRequest,
    SketchRect,
    WhiteboardAction,
    WhiteboardActionType,
    WhiteboardImperfectionFlag,
)
from app.core.whiteboard.sketch_compiler import GeminiSketchCompiler
from app.services.whiteboard_service import SketchResolutionOptions, resolve_sketch_actions


class _FakeSketchCompiler:
    """In-memory test double implementing ``WhiteboardSketchCompiler``."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.requests: list[SketchCompileRequest] = []

    async def compile(self, request: SketchCompileRequest) -> list[SketchRect]:
        self.requests.append(request)
        if self.fail:
            raise SketchCompileError("compiler offline")
        return [SketchRect(x=10.0, y=20.0, w=80.0, h=40.0)]


def _fake_genai_client(generate_content: Any) -> genai.Client:
    """Build a minimal fake ``genai.Client`` exposing ``aio.models.generate_content``."""
    return cast(
        genai.Client, SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
    )


@pytest.mark.unit
class TestGeminiSketchCompiler:
    """Verify prompt construction, structured JSON parsing, and timeout/error wrapping."""

    async def test_compiles_valid_json_and_attaches_revision_context_and_snapshot(self) -> None:
        payload = json.dumps(
            {
                "shapes": [
                    {"kind": "rect", "x": 10, "y": 25, "w": 80, "h": 35, "fill": "hachure"},
                    {"kind": "text", "x": 50, "y": 75, "text": "1/3", "size": "md"},
                ]
            }
        )
        generate = AsyncMock(return_value=SimpleNamespace(text=payload))
        compiler = GeminiSketchCompiler(
            client=_fake_genai_client(generate), model_name="gemini-helium", timeout_seconds=5.0
        )
        shapes = await compiler.compile(
            SketchCompileRequest(
                intent="Make all 3 parts equal",
                label="1/3 Bar",
                imperfections=(WhiteboardImperfectionFlag.UNEQUAL_SPACING,),
                representation_rules="Use clear labels.",
                previous_intent="3 unequal parts",
                previous_shapes=({"kind": "rect", "x": 10, "y": 25, "w": 80, "h": 35},),
                board_snapshot_bytes=b"fake-webp",
                board_snapshot_mime="image/webp",
            )
        )
        assert len(shapes) == 2
        assert shapes[0].kind == "rect"
        assert generate.await_count == 1
        assert generate.await_args is not None
        call_kwargs = generate.await_args.kwargs
        assert call_kwargs["model"] == "gemini-helium"
        contents = call_kwargs["contents"]
        assert isinstance(contents, list) and len(contents) == 2
        assert "Make all 3 parts equal" in contents[0].text
        assert "3 unequal parts" in contents[0].text
        assert "Use clear labels." in contents[0].text
        assert "whiteboard" in contents[0].text.lower()
        assert contents[1].inline_data.mime_type == "image/webp"

    async def test_wraps_invalid_json_and_timeout_as_sketch_compile_error(self) -> None:
        bad_client = _fake_genai_client(AsyncMock(return_value=SimpleNamespace(text="{broken")))
        compiler = GeminiSketchCompiler(client=bad_client, model_name="gemini-helium", timeout_seconds=2.0)
        with pytest.raises(SketchCompileError):
            await compiler.compile(SketchCompileRequest(intent="Draw a triangle"))

        async def _slow(**_kwargs: object) -> object:
            await asyncio.sleep(0.2)
            return SimpleNamespace(text="{}")

        slow_client = _fake_genai_client(_slow)
        timeout_compiler = GeminiSketchCompiler(client=slow_client, model_name="gemini-helium", timeout_seconds=0.01)
        with pytest.raises(SketchCompileError, match="timed out"):
            await timeout_compiler.compile(SketchCompileRequest(intent="Draw a triangle"))


@pytest.mark.unit
class TestResolveSketchActions:
    """Verify concurrent compilation, revision lookup, per-turn cap, and graceful fallback."""

    async def test_resolves_add_and_update_sketch_preserving_other_actions(self) -> None:
        compiler = _FakeSketchCompiler()
        actions = [
            WhiteboardAction(action=WhiteboardActionType.ADD_BOX, label="Tank"),
            WhiteboardAction(
                action=WhiteboardActionType.ADD_SKETCH,
                label="Pizza",
                intent="Pizza cut into 4 slices with 3 shaded",
            ),
            WhiteboardAction(
                action=WhiteboardActionType.UPDATE_SKETCH,
                element_id="el_sketch_1",
                intent="Make the 3 parts equal",
            ),
        ]
        existing = [
            {
                "id": "el_sketch_1",
                "kind": "sketch",
                "params": {
                    "intent": "3 unequal parts",
                    "shapes": [{"kind": "rect", "x": 10, "y": 20, "w": 80, "h": 40}],
                },
            }
        ]
        result = await resolve_sketch_actions(
            actions,
            compiler,
            SketchResolutionOptions(existing_elements=existing, representation_rules="Label fractions."),
        )
        assert result.fallback_triggered is False
        assert len(result.actions) == 3
        assert result.actions[0].action == WhiteboardActionType.ADD_BOX
        assert result.actions[1].action == WhiteboardActionType.ADD_SKETCH
        assert result.actions[1].shapes and len(result.actions[1].shapes) == 1
        assert result.actions[2].action == WhiteboardActionType.UPDATE_SKETCH
        assert result.actions[2].shapes and len(result.actions[2].shapes) == 1
        assert len(compiler.requests) == 2
        assert compiler.requests[1].previous_intent == "3 unequal parts"
        assert len(compiler.requests[1].previous_shapes) == 1

    async def test_degrades_gracefully_on_compiler_error_and_enforces_per_turn_cap(self) -> None:
        failing = _FakeSketchCompiler(fail=True)
        actions = [
            WhiteboardAction(
                action=WhiteboardActionType.ADD_SKETCH,
                element_id="el_s1",
                label="Bar",
                intent="Draw 1/3 fraction bar",
            ),
            WhiteboardAction(
                action=WhiteboardActionType.UPDATE_SKETCH,
                element_id="el_s0",
                intent="Fix slices",
            ),
        ]
        failed_res = await resolve_sketch_actions(actions, failing)
        assert failed_res.fallback_triggered is True
        assert len(failed_res.actions) == 1
        assert failed_res.actions[0].action == WhiteboardActionType.ADD_TEXT_NOTE
        assert failed_res.actions[0].text == "Draw 1/3 fraction bar"
        assert failed_res.actions[0].element_id == "el_s1"

        # Per-turn sketch cap degrades overflow sketches to text notes without calling compiler again
        ok_compiler = _FakeSketchCompiler()
        too_many = [
            WhiteboardAction(action=WhiteboardActionType.ADD_SKETCH, label=f"S{i}", intent=f"Sketch {i}")
            for i in range(MAX_SKETCHES_PER_TURN + 1)
        ]
        capped_res = await resolve_sketch_actions(too_many, ok_compiler)
        assert len(ok_compiler.requests) == MAX_SKETCHES_PER_TURN
        assert capped_res.fallback_triggered is True
        assert capped_res.actions[-1].action == WhiteboardActionType.ADD_TEXT_NOTE


@pytest.mark.unit
class TestClassroomSketchWiring:
    """Verify classroom prompt guidance and post-LLM sketch compilation hook."""

    def test_classroom_student_instruction_mentions_sketch_actions_when_whiteboard_enabled(self) -> None:
        from app.core.adk.prompts import build_student_system_instruction
        from app.core.adk.types import StudentProfile

        student = StudentProfile(
            id="student_maya",
            name="Maya",
            objective="Be Maya",
            instructions="Answer questions.",
            constraints="Stay in character.",
            context="4th grade math.",
            personality_description="Curious.",
        )
        with_wb = build_student_system_instruction(student, whiteboard_enabled=True)
        without_wb = build_student_system_instruction(student, whiteboard_enabled=False)
        assert "add_sketch" in with_wb
        assert "update_sketch" in with_wb
        assert "add_sketch" not in without_wb

    def test_sessions_extracts_representation_rules_from_nested_scenario_snapshot(self) -> None:
        from app.api.v1.sessions import _snapshot_representation_rules
        from app.models.simulation import SimulationSession

        run = SimulationSession(
            id="run-1",
            user_id=1,
            scenario_id=1,
            research_subject_id="subj",
            app_version="1",
            prompt_template_version="v1",
            scenario_snapshot={"scenario": {"whiteboard_enabled": True, "representation_rules": "Label all units."}},
        )
        assert _snapshot_representation_rules(run) == "Label all units."
