"""Unit tests for ADK routing, static prompts, multimodal stripping, telemetry, and task registry."""

import asyncio
import uuid
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.adk.events import Event
from google.adk.models.llm_request import LlmRequest
from google.adk.sessions import DatabaseSessionService, InMemorySessionService
from google.genai import types
from pydantic import BaseModel

from app.core.adk.models import build_thinking_config, parse_structured_json
from app.core.adk.prompts import (
    build_classroom_contents,
    build_inline_feedback_prompt,
    build_student_system_instruction,
    strip_historical_images_callback,
)
from app.core.adk.routing import (
    GEMINI_DECISION_2_MODEL,
    ROUTER_RULES_INSTRUCTIONS,
    build_decision_routing_criteria,
    build_router_prompt,
    fast_path_select_student,
    is_decision_model,
    route_student_with_llm,
)
from app.core.adk.session_service import create_adk_session_service
from app.core.adk.telemetry import adk_trace_context, setup_adk_telemetry
from app.core.adk.types import HistorySummary, StudentProfile
from app.core.config import Environment
from app.core.tasks import BackgroundTaskRegistry
from app.models.agent_llm_config import ThinkingLevel
from tests.helpers.adk_fakes import (
    load_seed_inline_feedback_config,
    load_seed_student_profiles,
    make_decision_response,
    make_mock_genai_client,
)

_SLE_STUDENTS = load_seed_student_profiles("Systems of Linear Equations")
_FISH_TANK_STUDENTS = load_seed_student_profiles("Fish Tank")
_STUDENTS = (
    _SLE_STUDENTS[0],
    replace(_SLE_STUDENTS[1], name="Sage Rivera"),
    _SLE_STUDENTS[2],
)


@pytest.mark.unit
class TestFastPathRouting:
    """Verify deterministic 0 ms student selection rules against real seeded personas."""

    def test_target_agent_id_takes_precedence(self):
        selected = fast_path_select_student("Sage, what do you think?", _STUDENTS, target_agent_id="student_3_puck")
        assert selected is not None
        assert selected.id == "student_3_puck"

    def test_single_student_roster_short_circuits_without_name(self):
        selected = fast_path_select_student("Who wants to explain why slopes differ?", (_SLE_STUDENTS[0],))
        assert selected is not None
        assert selected.id == "student_1_ash"

    def test_leading_vocative_first_name_matches(self):
        selected = fast_path_select_student("Sage, can you build on that idea?", _STUDENTS)
        assert selected is not None
        assert selected.id == "student_2_sage"

    def test_trailing_vocative_matches(self):
        selected = fast_path_select_student("What do you think, Sage Rivera?", _STUDENTS)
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

    @pytest.mark.parametrize(
        ("utterance", "students"),
        [
            ("Can someone build on Ash's idea?", _SLE_STUDENTS),
            ("Who can add on to what Ash just said?", _SLE_STUDENTS),
            ("Does anyone disagree with Vex?", _FISH_TANK_STUDENTS),
            ("Thanks Chipper, can someone else share their strategy?", _FISH_TANK_STUDENTS),
            ("What do you all think about what Puck shared?", _SLE_STUDENTS),
            ("Can another student connect their work to Riven?", _FISH_TANK_STUDENTS),
            ("Okay Ash, can someone else build on that?", _SLE_STUDENTS),
            ("Hey Ash, thanks! Who else has a different way?", _SLE_STUDENTS),
            ("Well Ash, let us hear from another student.", _SLE_STUDENTS),
            ("Now Chipper, can someone else share their strategy?", _FISH_TANK_STUDENTS),
            ("Ash, great job—Sage, what do you think?", _SLE_STUDENTS),
            ("So Ash, what do you all think about that?", _SLE_STUDENTS),
        ],
    )
    def test_third_person_references_defer_to_router(self, utterance: str, students: tuple[StudentProfile, ...]):
        assert fast_path_select_student(utterance, students) is None

    def test_direct_vocative_add_on_still_matches(self):
        selected = fast_path_select_student(
            "Chipper, can you add on to Vex's response using your groups of 3 strategy?",
            _FISH_TANK_STUDENTS,
        )
        assert selected is not None
        assert selected.id == "student_2_chipper"

    def test_no_name_or_empty_returns_none(self):
        assert fast_path_select_student("Who wants to explain why slopes differ?", _SLE_STUDENTS) is None
        assert fast_path_select_student("   ", _SLE_STUDENTS) is None
        assert fast_path_select_student("Ash", ()) is None


@pytest.mark.unit
class TestLlmRouting:
    """Verify 5-rule real-seed routing prompts, Gemini Decision 2, and generative fallback."""

    @pytest.mark.parametrize(
        ("scenario_name", "expected_distinguishers"),
        [
            (
                "Systems of Linear Equations",
                ("opposite-reciprocal", "Speak after the first student", "singularly using the slope"),
            ),
            (
                "Fish Tank",
                ("three groups", "groups of 3", "match whenever you see a 3"),
            ),
        ],
    )
    def test_real_seed_students_produce_distinct_distinguishing_router_profiles(
        self,
        scenario_name: str,
        expected_distinguishers: tuple[str, ...],
    ):
        students = load_seed_student_profiles(scenario_name)
        criteria = build_decision_routing_criteria(students)
        assert len(criteria) == len(students) == 3
        # Every student must have a distinct profile (not identical 160-char boilerplate).
        assert len(set(criteria.values())) == len(students)

        prompt = build_router_prompt("Can someone else add on to that strategy?", students, [])
        combined_criteria = "\n".join(criteria.values()).lower()
        for phrase in expected_distinguishers:
            assert phrase.lower() in combined_criteria
            assert phrase.lower() in prompt.lower()

    def test_router_includes_all_five_langgraph_routing_rules(self):
        prompt = build_router_prompt("Who else wants to share?", _SLE_STUDENTS, [])
        for text in (ROUTER_RULES_INSTRUCTIONS, prompt):
            assert "[StudentName]" in text
            assert "by name" in text.lower()
            assert "not yet spoken" in text.lower()
            assert "follow-up" in text.lower()
            assert "profile" in text.lower()

    def test_router_prompt_keeps_at_least_eighty_events_with_display_names(self):
        history = [
            HistorySummary(speaker="Teacher" if idx % 2 == 0 else "student_1_ash", text=f"Turn {idx} " + "x" * 200)
            for idx in range(90)
        ]
        prompt = build_router_prompt("Explain parallel lines.", _SLE_STUDENTS, history)
        assert "Turn 0 " not in prompt
        assert "Turn 9 " not in prompt
        assert "Turn 10 " in prompt
        assert "Turn 89 " in prompt
        assert "[Ash]:" in prompt
        assert "student_1_ash:" not in prompt
        assert "..." in prompt

    def test_is_decision_model_identifies_gemini_decision_family(self):
        assert is_decision_model(GEMINI_DECISION_2_MODEL) is True
        assert is_decision_model("gemini-decision-1") is True
        assert is_decision_model("gemini-helium") is False
        assert is_decision_model("gemini-4-neon") is False

    async def test_route_student_with_decision_2_uses_decisions_api_and_real_seed_criteria(self):
        fake_client = make_mock_genai_client(decision_choice="student_2_sage")
        history = [
            HistorySummary(speaker="Teacher", text="What do we know about a second line?"),
            HistorySummary(speaker="student_1_ash", text="Opposite reciprocal slope and same y-intercept."),
        ]

        decision = await route_student_with_llm(
            client=fake_client,
            model_name=GEMINI_DECISION_2_MODEL,
            teacher_text="Can someone else build on what Ash just said?",
            students=_SLE_STUDENTS,
            recent_history=history,
            thinking_level=ThinkingLevel.MINIMAL,
        )

        assert decision.selected_student.id == "student_2_sage"
        assert decision.used_fast_path is False
        assert decision.router_ms >= 0.0
        fake_client.aio.decisions.create.assert_awaited_once()
        fake_client.aio.models.generate_content.assert_not_awaited()

        call_kwargs = fake_client.aio.decisions.create.call_args.kwargs
        assert call_kwargs["model"] == GEMINI_DECISION_2_MODEL
        assert "[Ash]:" in call_kwargs["input"]
        assert "Can someone else build on what Ash just said?" in call_kwargs["input"]
        question = call_kwargs["questions"]["answering_student"]
        assert question.type == "choice"
        assert set(question.criteria.keys()) == {"student_1_ash", "student_2_sage", "student_3_puck"}
        assert len(set(question.criteria.values())) == 3
        assert "not yet spoken" in str(question.instructions).lower()

    async def test_route_student_with_decision_2_handles_uuid_student_ids(self):
        uuid_students = tuple(replace(student, id=str(uuid.uuid4())) for student in _FISH_TANK_STUDENTS)
        target_uuid = uuid_students[1].id
        fake_client = make_mock_genai_client(decision_choice=target_uuid)

        decision = await route_student_with_llm(
            client=fake_client,
            model_name=GEMINI_DECISION_2_MODEL,
            teacher_text="Who can add on to Vex's response?",
            students=uuid_students,
        )

        assert decision.selected_student.id == target_uuid
        assert decision.selected_student.name == "Chipper"

    async def test_route_student_with_single_student_skips_api_call(self):
        fake_client = make_mock_genai_client()

        decision = await route_student_with_llm(
            client=fake_client,
            model_name=GEMINI_DECISION_2_MODEL,
            teacher_text="Explain?",
            students=(_SLE_STUDENTS[0],),
        )

        assert decision.selected_student.id == "student_1_ash"
        assert decision.used_fast_path is True
        assert decision.router_ms == 0.0
        fake_client.aio.decisions.create.assert_not_awaited()
        fake_client.aio.models.generate_content.assert_not_awaited()

    async def test_route_student_with_generative_model_uses_enum_schema_and_uuid_safe_token_cap(self):
        fake_client = MagicMock()
        fake_client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text="student_2_sage"))

        decision = await route_student_with_llm(
            client=fake_client,
            model_name="gemini-helium",
            teacher_text="Who can critique that?",
            students=_SLE_STUDENTS,
            thinking_level=ThinkingLevel.MINIMAL,
        )

        assert decision.selected_student.id == "student_2_sage"
        assert decision.used_fast_path is False
        assert decision.router_ms >= 0.0
        call_kwargs = fake_client.aio.models.generate_content.call_args.kwargs
        gen_config = call_kwargs["config"]
        assert gen_config.response_mime_type == "text/x.enum"
        assert gen_config.max_output_tokens >= 64
        assert gen_config.thinking_config.thinking_level == types.ThinkingLevel.MINIMAL
        assert "opposite-reciprocal" in call_kwargs["contents"].lower()
        assert "not yet spoken" in call_kwargs["contents"].lower()

    async def test_route_student_with_llm_falls_back_on_unexpected_output(self):
        fake_client = make_mock_genai_client()
        fake_client.aio.decisions.create = AsyncMock(return_value=make_decision_response("unknown_id"))

        decision = await route_student_with_llm(
            client=fake_client,
            model_name=GEMINI_DECISION_2_MODEL,
            teacher_text="Explain?",
            students=_SLE_STUDENTS,
        )
        assert decision.selected_student.id == "student_1_ash"


@pytest.mark.unit
class TestPromptsAndCallbacks:
    """Verify real-seed static prompts, inline feedback display names, and image stripping."""

    def test_student_instruction_is_byte_identical_for_real_seed_persona(self):
        student = _SLE_STUDENTS[0]
        first = build_student_system_instruction(student, representation_rules=r"Use \frac{x}{2} and y = {m}x + {b}")
        second = build_student_system_instruction(student, representation_rules=r"Use \frac{x}{2} and y = {m}x + {b}")
        assert first == second
        assert "opposite-reciprocal" in first
        assert "<REPRESENTATION_RULES>" in first

    def test_inline_feedback_prompt_uses_real_seed_config_and_display_names(self):
        cfg = load_seed_inline_feedback_config("Systems of Linear Equations")
        prompt = build_inline_feedback_prompt(
            config=cfg,
            teacher_text="Why did you flip the slope?",
            student_name="Ash",
            student_reply="Because opposite reciprocals intersect.",
            recent_history=[
                HistorySummary(speaker="Teacher", text="Let's start with y = 2/5 x + 1."),
                HistorySummary(speaker="student_1_ash", text="I flipped the slope to -5/2."),
            ],
            student_names={"student_1_ash": "Ash", "student_2_sage": "Sage"},
        )
        assert "Why did you flip the slope?" in prompt
        assert "Because opposite reciprocals intersect." in prompt
        assert "Ash: I flipped the slope to -5/2." in prompt
        assert "student_1_ash" not in prompt
        assert "role of y-intercept" in prompt

    def test_inline_feedback_prompt_retains_full_eighty_event_history(self):
        cfg = load_seed_inline_feedback_config("Systems of Linear Equations")
        history = [
            HistorySummary(speaker="Teacher" if idx % 2 == 0 else "student_1_ash", text=f"Event {idx}")
            for idx in range(90)
        ]
        prompt = build_inline_feedback_prompt(
            config=cfg,
            teacher_text="Summarize both ideas.",
            student_name="Sage",
            student_reply="Different slopes intersect once.",
            recent_history=history,
            student_names={"student_1_ash": "Ash", "student_2_sage": "Sage"},
        )
        assert "Event 9\n" not in prompt
        assert "Event 10" in prompt
        assert "Event 89" in prompt

    def test_build_classroom_contents_trims_leading_model_role_after_truncation(self):
        events = [
            Event(
                invocation_id="inv-1",
                author="classroom_student",
                content=types.Content(role="model", parts=[types.Part(text="Orphaned Ash reply")]),
                custom_metadata={"selected_student_id": "student_1_ash", "student_name": "Ash"},
            ),
            Event(
                invocation_id="inv-2",
                author="user",
                content=types.Content(role="user", parts=[types.Part(text="Sage, what do you think?")]),
            ),
            Event(
                invocation_id="inv-2",
                author="classroom_student",
                content=types.Content(role="model", parts=[types.Part(text="Any different slope works.")]),
                custom_metadata={"selected_student_id": "student_2_sage", "student_name": "Sage"},
            ),
            Event(
                invocation_id="inv-3",
                author="user",
                content=types.Content(role="user", parts=[types.Part(text="Ash, respond to Sage.")]),
            ),
        ]
        contents = build_classroom_contents(
            events,
            selected_student_id="student_1_ash",
            student_names={"student_1_ash": "Ash", "student_2_sage": "Sage"},
        )
        assert contents
        assert contents[0].role == "user"
        joined = "\n".join(part.text or "" for content in contents for part in (content.parts or []))
        assert "Orphaned Ash reply" not in joined
        assert "[Sage]: Any different slope works." in joined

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

    def test_parse_structured_json_strips_markdown_fences_and_rejects_empty(self):
        class _Sample(BaseModel):
            items: list[str]

        fenced = '```JSON\n{"items": ["a", "b"]}\n```'
        parsed = parse_structured_json(fenced, _Sample)
        assert parsed.items == ["a", "b"]
        with pytest.raises(ValueError, match="Empty structured JSON"):
            parse_structured_json("   ", _Sample)

    def test_create_adk_session_service_branches(self):
        forced_svc, forced_engine = create_adk_session_service(force_in_memory=True)
        assert isinstance(forced_svc, InMemorySessionService)
        assert forced_engine is None

        with patch("app.core.adk.session_service.build_database_url", return_value="sqlite+aiosqlite:///:memory:"):
            sqlite_svc, sqlite_engine = create_adk_session_service()
            assert isinstance(sqlite_svc, InMemorySessionService)
            assert sqlite_engine is None

        fake_engine = MagicMock()
        fake_db_service = MagicMock(spec=DatabaseSessionService)
        with (
            patch(
                "app.core.adk.session_service.build_database_url",
                return_value="postgresql+asyncpg://user:pw@localhost/rehearsed",
            ),
            patch("app.core.adk.session_service.create_async_engine", return_value=fake_engine) as mock_engine,
            patch("app.core.adk.session_service.DatabaseSessionService", return_value=fake_db_service) as mock_db_svc,
        ):
            pg_svc, pg_engine = create_adk_session_service()
            assert pg_svc is fake_db_service
            assert pg_engine is fake_engine
            assert mock_engine.call_args.kwargs["connect_args"] == {"server_settings": {"search_path": "adk"}}
            mock_db_svc.assert_called_once_with(db_engine=fake_engine)

    def test_setup_adk_telemetry_env_and_idempotency(self):
        from app.core.adk import telemetry as telemetry_mod

        original_state = telemetry_mod._state.instrumented
        telemetry_mod._state.instrumented = False
        try:
            with patch.object(telemetry_mod.settings, "ENVIRONMENT", Environment.TEST):
                assert setup_adk_telemetry() is False

            with (
                patch.object(telemetry_mod.settings, "ENVIRONMENT", Environment.DEVELOPMENT),
                patch.object(telemetry_mod.settings, "LANGFUSE_PUBLIC_KEY", ""),
                patch.object(telemetry_mod.settings, "LANGFUSE_SECRET_KEY", ""),
            ):
                assert setup_adk_telemetry() is False

            mock_inst = MagicMock()
            with (
                patch.object(telemetry_mod.settings, "ENVIRONMENT", Environment.DEVELOPMENT),
                patch.object(telemetry_mod.settings, "LANGFUSE_PUBLIC_KEY", "pk-test"),
                patch.object(telemetry_mod.settings, "LANGFUSE_SECRET_KEY", "sk-test"),
                patch("openinference.instrumentation.google_adk.GoogleADKInstrumentor", return_value=mock_inst),
            ):
                assert setup_adk_telemetry() is True
                assert setup_adk_telemetry() is True
                mock_inst.instrument.assert_called_once()
        finally:
            telemetry_mod._state.instrumented = original_state

    async def test_observed_adk_functions_do_not_serialize_genai_client_inputs(self):
        """Regression: Langfuse @observe must not deepcopy genai.Client / AsyncHttpx2Client."""
        import asyncio
        import gc
        import json
        from contextlib import nullcontext

        from langfuse._utils.serializer import EventSerializer

        from app.core.adk.inline_feedback import InlineFeedbackRequest, generate_and_persist_inline_feedback
        from app.core.adk.models import build_vertex_client

        client = build_vertex_client(project="test-proj", location="global")
        _ = client.aio.decisions
        _ = client._api_client._async_httpx_client._client_for_running_loop()

        captured_inputs: list[object] = []

        class _FakeLangfuseClient:
            def start_as_current_observation(self, *, input=None, **_kwargs):
                captured_inputs.append(input)
                json.dumps(input, cls=EventSerializer)
                span = MagicMock()
                return nullcontext(span)

        loop = asyncio.get_running_loop()
        loop_exceptions: list[dict[str, object]] = []
        previous_handler = loop.get_exception_handler()
        loop.set_exception_handler(lambda _loop, context: loop_exceptions.append(context))

        fake_db = MagicMock()
        fake_uow = MagicMock()
        fake_uow.simulation_sessions.upsert_inline_feedback = AsyncMock()
        fake_db.unit_of_work.return_value.__aenter__ = AsyncMock(return_value=fake_uow)
        fake_db.unit_of_work.return_value.__aexit__ = AsyncMock(return_value=False)

        inline_request = InlineFeedbackRequest(
            session_id="run-1",
            turn_id="turn-1",
            model_name="gemini-helium",
            thinking_level=ThinkingLevel.LOW,
            config=load_seed_inline_feedback_config("Systems of Linear Equations"),
            teacher_text="Why do the slopes differ?",
            student_name="Ash",
            student_reply="Because one is negative.",
        )

        try:
            with (
                patch("langfuse._client.observe.get_client", return_value=_FakeLangfuseClient()),
                patch.object(
                    client.aio.models,
                    "generate_content",
                    new=AsyncMock(return_value=SimpleNamespace(text='{"feedback_items": ["Nice probe."]}')),
                ),
            ):
                await route_student_with_llm(
                    client=client,
                    model_name=GEMINI_DECISION_2_MODEL,
                    teacher_text="Explain?",
                    students=(_SLE_STUDENTS[0],),
                )
                items = await generate_and_persist_inline_feedback(
                    inline_request,
                    client=client,
                    database_service=fake_db,
                )

            assert items == ["Nice probe."]
            gc.collect()
            await asyncio.sleep(0)
            await client.aio.aclose()
            client.close()
        finally:
            loop.set_exception_handler(previous_handler)

        assert captured_inputs == [None, None]
        assert loop_exceptions == []
