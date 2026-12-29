"""Unit tests for ADK routing, static prompts, multimodal stripping, telemetry, and task registry."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from app.core.adk.models import build_thinking_config
from app.core.adk.prompts import (
    build_inline_feedback_prompt,
    build_student_system_instruction,
    strip_historical_images_callback,
)
from app.core.adk.routing import build_router_prompt, fast_path_select_student, route_student_with_llm
from app.core.adk.telemetry import adk_trace_context
from app.core.adk.types import HistorySummary, InlineFeedbackConfig, StudentProfile
from app.core.tasks import BackgroundTaskRegistry
from app.models.agent_llm_config import ThinkingLevel

_STUDENTS = (
    StudentProfile(id="student_1_ash", name="Ash", objective="Broad algebraic thinker."),
    StudentProfile(id="student_2_sage", name="Sage Rivera", objective="Checks peers' slope reasoning."),
    StudentProfile(id="student_3_puck", name="Puck", objective="Tests minimal conditions."),
)


@pytest.mark.unit
class TestFastPathRouting:
    """Verify deterministic 0 ms student selection rules."""

    def test_target_agent_id_takes_precedence(self):
        selected = fast_path_select_student("Sage, what do you think?", _STUDENTS, target_agent_id="student_3_puck")
        assert selected is not None
        assert selected.id == "student_3_puck"

    def test_single_vocative_first_name_matches(self):
        selected = fast_path_select_student("Sage, can you build on that idea?", _STUDENTS)
        assert selected is not None
        assert selected.id == "student_2_sage"

    def test_full_name_matches(self):
        selected = fast_path_select_student("What about Sage Rivera?", _STUDENTS)
        assert selected is not None
        assert selected.id == "student_2_sage"

    def test_ambiguous_multi_student_mention_returns_none(self):
        assert fast_path_select_student("Ash and Puck, compare your methods.", _STUDENTS) is None

    def test_leading_vocative_wins_even_when_peer_is_mentioned(self):
        selected = fast_path_select_student(
            "Sage, do we really have to use the opposite-reciprocal slope like Ash did?",
            _STUDENTS,
        )
        assert selected is not None
        assert selected.id == "student_2_sage"

    def test_possessive_third_person_mention_falls_through_to_router(self):
        assert fast_path_select_student("Can someone build on Ash's idea?", _STUDENTS) is None

    def test_no_name_or_empty_returns_none(self):
        assert fast_path_select_student("Who wants to explain why slopes differ?", _STUDENTS) is None
        assert fast_path_select_student("   ", _STUDENTS) is None
        assert fast_path_select_student("Ash", ()) is None


@pytest.mark.unit
class TestLlmRouting:
    """Verify compact enum-constrained LLM router prompt and config."""

    def test_router_prompt_keeps_only_last_four_turns(self):
        history = [HistorySummary(speaker="Teacher", text=f"Turn {idx} " + "x" * 200) for idx in range(6)]
        prompt = build_router_prompt("Explain parallel lines.", _STUDENTS, history)
        assert "Turn 0" not in prompt
        assert "Turn 1" not in prompt
        assert "Turn 2" in prompt
        assert "Turn 5" in prompt
        assert "..." in prompt

    async def test_route_student_with_llm_uses_enum_schema_and_token_cap(self):
        fake_client = MagicMock()
        fake_client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text="student_2_sage"))

        decision = await route_student_with_llm(
            client=fake_client,
            model_name="gemini-helium",
            teacher_text="Who can critique that?",
            students=_STUDENTS,
            thinking_level=ThinkingLevel.MINIMAL,
        )

        assert decision.selected_student.id == "student_2_sage"
        assert decision.used_fast_path is False
        assert decision.router_ms >= 0.0
        call_kwargs = fake_client.aio.models.generate_content.call_args.kwargs
        gen_config = call_kwargs["config"]
        assert gen_config.response_mime_type == "text/x.enum"
        assert gen_config.max_output_tokens == 16
        assert gen_config.thinking_config.thinking_level == types.ThinkingLevel.MINIMAL

    async def test_route_student_with_llm_falls_back_on_unexpected_output(self):
        fake_client = MagicMock()
        fake_client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text="unknown_id"))

        decision = await route_student_with_llm(
            client=fake_client,
            model_name="gemini-helium",
            teacher_text="Explain?",
            students=_STUDENTS,
        )
        assert decision.selected_student.id == "student_1_ash"


@pytest.mark.unit
class TestPromptsAndCallbacks:
    """Verify static prefix determinism, inline feedback prompts, and image stripping."""

    def test_student_instruction_is_byte_identical_for_prefix_caching(self):
        student = StudentProfile(
            id="s1",
            name="Ash",
            objective="Explain slopes",
            instructions="Stay in character",
            constraints="Keep brief",
            context="Algebra I",
            personality_description="Curious",
        )
        first = build_student_system_instruction(student, representation_rules="Use y = mx + b")
        second = build_student_system_instruction(student, representation_rules="Use y = mx + b")
        assert first == second
        assert "<REPRESENTATION_RULES>" in first

    def test_inline_feedback_prompt_includes_latest_exchange(self):
        cfg = InlineFeedbackConfig(
            objective="Coach questioning",
            instructions="Give 2 tips",
            constraints="Stay positive",
            context="Middle school math",
        )
        prompt = build_inline_feedback_prompt(
            config=cfg,
            teacher_text="Why did you flip the slope?",
            student_name="Ash",
            student_reply="Because opposite reciprocals intersect.",
            recent_history=[HistorySummary(speaker="Teacher", text="Let's start.")],
        )
        assert "Why did you flip the slope?" in prompt
        assert "Because opposite reciprocals intersect." in prompt

    def test_strip_historical_images_keeps_only_latest_turn_image(self):
        old_img = types.Part.from_bytes(data=b"old-png", mime_type="image/png")
        old_file = types.Part.from_uri(file_uri="gs://bucket/old.png", mime_type="image/png")
        new_img = types.Part.from_bytes(data=b"new-png", mime_type="image/png")

        req = LlmRequest(
            contents=[
                types.Content(role="user", parts=[types.Part(text="Earlier"), old_img]),
                types.Content(role="user", parts=[old_file]),
                types.Content(role="user", parts=[types.Part(text="Now"), new_img]),
            ]
        )

        strip_historical_images_callback(MagicMock(), req)

        # Turn 0 retains text only
        assert all(part.inline_data is None for part in req.contents[0].parts)
        assert req.contents[0].parts[0].text == "Earlier"
        # Turn 1 image-only content gets placeholder text
        assert req.contents[1].parts[0].file_data is None
        assert "omitted" in (req.contents[1].parts[0].text or "")
        # Latest turn preserves image bytes intact
        assert any(part.inline_data is not None for part in req.contents[2].parts)

    def test_build_thinking_config_maps_all_levels(self):
        for level in ThinkingLevel:
            cfg = build_thinking_config(level)
            assert cfg.thinking_level is not None
            assert cfg.include_thoughts is False


@pytest.mark.unit
class TestTelemetryAndTaskRegistry:
    """Verify IRB-safe trace context propagation and background task draining."""

    def test_adk_trace_context_passes_opaque_subject_id(self):
        with patch("app.core.adk.telemetry.propagate_attributes") as mock_propagate:
            mock_propagate.return_value.__enter__ = MagicMock(return_value=None)
            mock_propagate.return_value.__exit__ = MagicMock(return_value=False)

            with adk_trace_context(run_id="run-123", research_subject_id="subj_abcdef", metadata={"turn_id": "t1"}):
                pass

            mock_propagate.assert_called_once()
            kwargs = mock_propagate.call_args.kwargs
            assert kwargs["session_id"] == "run-123"
            assert kwargs["user_id"] == "subj_abcdef"
            assert kwargs["metadata"] == {"turn_id": "t1"}

    async def test_background_task_registry_tracks_and_drains(self):
        registry = BackgroundTaskRegistry()
        completed = []

        async def work() -> None:
            await asyncio.sleep(0.01)
            completed.append("ok")

        async def boom() -> None:
            raise RuntimeError("expected test failure")

        registry.spawn(work(), name="ok_task")
        registry.spawn(boom(), name="fail_task")
        assert registry.active_count == 2

        await registry.drain(max_wait_seconds=2.0)
        assert completed == ["ok"]
        assert registry.active_count == 0
