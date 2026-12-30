"""End-to-end ADK tests using real SQLite ``DatabaseSessionService`` and seeded YAML prompts."""

import asyncio
import logging
import uuid
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google import genai
from google.adk.events import Event
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService
from google.genai import types

from app.core.adk.classroom_agent import CLASSROOM_STUDENT_AGENT_NAME
from app.core.adk.models import build_vertex_client
from app.core.adk.orchestrator import ADK_APP_NAME, ADKClassroomOrchestrator, ADKOrchestratorDeps
from app.core.adk.routing import GEMINI_DECISION_2_MODEL
from app.core.adk.types import AgentRuntimeConfig, ScenarioTurnSnapshot, StudentProfile
from app.core.config import settings
from app.core.domain import TurnRequest, TurnStreamEventType, WhiteboardContext
from app.models.agent_llm_config import AgentType, ThinkingLevel
from tests.helpers.adk_fakes import (
    CallTracker,
    FakeStudentLlm,
    load_seed_student_profiles,
    make_decision_response,
    make_mock_genai_client,
)


def _make_snapshot(
    students: tuple[StudentProfile, ...] | None = None,
    *,
    feedback_enabled: bool = False,
    representation_rules: str = "",
    router_model_name: str = GEMINI_DECISION_2_MODEL,
    has_persisted_run: bool = False,
) -> ScenarioTurnSnapshot:
    resolved_students = students or load_seed_student_profiles("Systems of Linear Equations")
    return ScenarioTurnSnapshot(
        scenario_id=1,
        scenario_name="Systems of Linear Equations",
        whiteboard_enabled=False,
        in_the_moment_feedback_enabled=feedback_enabled,
        students=resolved_students,
        agent_configs={
            AgentType.STUDENT_AGENT.value: AgentRuntimeConfig(
                model_name="gemini-helium",
                thinking_level=ThinkingLevel.LOW,
            ),
            AgentType.STUDENT_CHOICE_AGENT.value: AgentRuntimeConfig(
                model_name=router_model_name,
                thinking_level=ThinkingLevel.MINIMAL,
            ),
        },
        research_subject_id="subj_test_0001",
        app_version="test-v1",
        prompt_template_version="p-v1",
        representation_rules=representation_rules,
        has_persisted_run=has_persisted_run,
    )


class _RequestRecorder:
    """Mutable container recording outbound ``LlmRequest`` details across turns."""

    def __init__(self) -> None:
        self.contents_per_call: list[list[str]] = []
        self.image_counts_per_call: list[int] = []
        self.system_instructions: list[str] = []


class _RecordingStudentLlm(FakeStudentLlm):
    """Fake student LLM recording outbound contents, inline images, and system instruction."""

    recorder: _RequestRecorder

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False):
        snapshot: list[str] = []
        image_count = 0
        for content in llm_request.contents or []:
            texts = [part.text for part in (content.parts or []) if part.text]
            for part in content.parts or []:
                if part.inline_data is not None and (part.inline_data.mime_type or "").startswith("image/"):
                    image_count += 1
            snapshot.append(f"{content.role}:{' '.join(texts)}")
        self.recorder.contents_per_call.append(snapshot)
        self.recorder.image_counts_per_call.append(image_count)
        sys_inst = llm_request.config.system_instruction if llm_request.config else ""
        self.recorder.system_instructions.append(str(sys_inst or ""))
        async for response in super().generate_content_async(llm_request, stream=stream):
            yield response


class _ThoughtOnlyLlm(FakeStudentLlm):
    """Fake student LLM returning only hidden Gemini thought parts (no visible reply)."""

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False):
        del llm_request, stream
        self.tracker.count += 1
        yield LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text="hidden reasoning", thought=True)]),
            partial=False,
            turn_complete=True,
        )


async def _make_sqlite_session_service() -> DatabaseSessionService:
    """Create an isolated in-memory SQLite ``DatabaseSessionService`` with tables prepared."""
    service = DatabaseSessionService(db_url="sqlite+aiosqlite:///:memory:")
    await service.prepare_tables()
    return service


@pytest.mark.unit
class TestSimplifiedAdkRuntimeWithDatabaseSessionService:
    """Verify single-agent ADK orchestration on real SQLite ``DatabaseSessionService``."""

    async def test_fast_path_turn_uses_single_db_read_two_writes_and_no_routing_rows(
        self,
        caplog: pytest.LogCaptureFixture,
    ):
        session_service = await _make_sqlite_session_service()
        snapshot = _make_snapshot()
        recorder = _RequestRecorder()
        tracker = CallTracker()
        replies = iter(["I flipped the slope.", "Any different slope works."])

        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=MagicMock(),
                session_service=session_service,
                genai_client=make_mock_genai_client(),
                model_factory=lambda name, _client: _RecordingStudentLlm(
                    model=name,
                    reply_chunks=[next(replies)],
                    tracker=tracker,
                    recorder=recorder,
                ),
            )
        )

        get_spy = AsyncMock(wraps=session_service.get_session)
        append_spy = AsyncMock(wraps=session_service.append_event)
        caplog.set_level(logging.WARNING)
        try:
            with (
                patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)),
                patch.object(session_service, "get_session", side_effect=get_spy),
                patch.object(session_service, "append_event", side_effect=append_spy),
            ):
                events_1 = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-db-1",
                            user_id=1,
                            scenario_id=1,
                            turn_id="turn-1",
                            teacher_text="Ash, what is the slope?",
                            target_agent_id="student_1_ash",
                        )
                    )
                ]
                assert get_spy.await_count == 1
                assert append_spy.await_count == 2

                events_2 = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-db-1",
                            user_id=1,
                            scenario_id=1,
                            turn_id="turn-2",
                            teacher_text="Sage, respond to Ash.",
                            target_agent_id="student_2_sage",
                        )
                    )
                ]
                assert get_spy.await_count == 2
                assert append_spy.await_count == 4

            assert "unknown agent" not in caplog.text.lower()
            assert any(e.type == TurnStreamEventType.STUDENT_RESPONSE for e in events_1)
            assert any(e.type == TurnStreamEventType.STUDENT_RESPONSE for e in events_2)

            # Verify Sage saw clean [Ash]: ... without ADK fencing or raw IDs.
            sage_context = "\n".join(recorder.contents_per_call[1])
            assert "[Ash]: I flipped the slope." in sage_context
            assert "BEGIN_QUOTED_AGENT_CONTENT" not in sage_context
            assert "student_1_ash" not in sage_context

            # Stored DB events must contain ONLY teacher + student rows (zero empty routing rows).
            session = await session_service.get_session(app_name=ADK_APP_NAME, user_id="1", session_id="run-db-1")
            assert session is not None
            assert len(session.events) == 4
            assert [e.author for e in session.events] == [
                "user",
                CLASSROOM_STUDENT_AGENT_NAME,
                "user",
                CLASSROOM_STUDENT_AGENT_NAME,
            ]
            assert session.events[0].custom_metadata == {"parent_turn_id": "turn-1"}
            assert session.events[1].custom_metadata == {
                "parent_turn_id": "turn-1",
                "selected_student_id": "student_1_ash",
                "student_name": "Ash",
                "turn_status": "completed",
            }
            assert session.events[2].custom_metadata == {"parent_turn_id": "turn-2"}
            assert session.events[3].custom_metadata == {
                "parent_turn_id": "turn-2",
                "selected_student_id": "student_2_sage",
                "student_name": "Sage",
                "turn_status": "completed",
            }
        finally:
            await session_service.db_engine.dispose()

    async def test_bounded_history_window_limits_prompt_without_compaction_llm_calls(self):
        session_service = await _make_sqlite_session_service()
        snapshot = _make_snapshot()
        recorder = _RequestRecorder()
        tracker = CallTracker()

        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=MagicMock(),
                session_service=session_service,
                genai_client=make_mock_genai_client(),
                model_factory=lambda name, _client: _RecordingStudentLlm(
                    model=name,
                    reply_chunks=[f"Reply {tracker.count + 1}"],
                    tracker=tracker,
                    recorder=recorder,
                ),
            )
        )
        try:
            with (
                patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)),
                patch.object(settings, "ADK_MAX_HISTORY_EVENTS", 4),
            ):
                for idx in range(5):
                    _ = [
                        e
                        async for e in orchestrator.stream_turn(
                            TurnRequest(
                                run_id="run-window",
                                user_id=1,
                                scenario_id=1,
                                turn_id=f"turn-{idx}",
                                teacher_text=f"Ash, question number {idx}?",
                                target_agent_id="student_1_ash",
                            )
                        )
                    ]

            # Exactly 5 student LLM calls (zero extra compaction summarizer LLM calls).
            assert tracker.count == 5
            # Turn 5 prompt sees bounded recent window (<= 5 entries: 4 prior + current turn), not Turn 0.
            last_prompt = "\n".join(recorder.contents_per_call[-1])
            assert "question number 0?" not in last_prompt
            assert "question number 4?" in last_prompt

            # All 10 raw events remain intact in DB for transcripts and research export.
            session = await session_service.get_session(app_name=ADK_APP_NAME, user_id="1", session_id="run-window")
            assert session is not None
            assert len(session.events) == 10
        finally:
            await session_service.db_engine.dispose()

    async def test_whiteboard_image_is_sent_transiently_and_never_persisted_to_db(self):
        session_service = await _make_sqlite_session_service()
        snapshot = _make_snapshot()
        recorder = _RequestRecorder()
        tracker = CallTracker()

        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=MagicMock(),
                session_service=session_service,
                genai_client=make_mock_genai_client(),
                model_factory=lambda name, _client: _RecordingStudentLlm(
                    model=name,
                    reply_chunks=["I see the line on the board."],
                    tracker=tracker,
                    recorder=recorder,
                ),
            )
        )
        try:
            with patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)):
                _ = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-wb-img",
                            user_id=1,
                            scenario_id=1,
                            turn_id="wb-1",
                            teacher_text="Ash, look at this sketch.",
                            target_agent_id="student_1_ash",
                            whiteboard=WhiteboardContext(
                                image_bytes=b"\x89PNG-fake-board-image",
                                freehand_changed=True,
                                narrated_board="Line y = 2/5 x + 1 plotted.",
                            ),
                        )
                    )
                ]
                _ = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-wb-img",
                            user_id=1,
                            scenario_id=1,
                            turn_id="wb-2",
                            teacher_text="Ash, what about a parallel line?",
                            target_agent_id="student_1_ash",
                            whiteboard=WhiteboardContext(
                                image_bytes=b"\x89PNG-ignored-when-no-freehand-change",
                                freehand_changed=False,
                                narrated_board="Line y = 2/5 x + 1 plotted.",
                            ),
                        )
                    )
                ]

            assert recorder.image_counts_per_call == [1, 0]
            session = await session_service.get_session(app_name=ADK_APP_NAME, user_id="1", session_id="run-wb-img")
            assert session is not None
            for event in session.events:
                for part in (event.content.parts if event.content else []) or []:
                    assert part.inline_data is None
        finally:
            await session_service.db_engine.dispose()

    async def test_router_and_student_latency_telemetry_are_strictly_separated(self):
        session_service = await _make_sqlite_session_service()
        snapshot = _make_snapshot()
        genai_client = make_mock_genai_client(decision_choice="student_2_sage")

        async def _slow_decision(**_kwargs):
            await asyncio.sleep(0.2)
            return make_decision_response("student_2_sage")

        genai_client.aio.decisions.create = AsyncMock(side_effect=_slow_decision)
        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=MagicMock(),
                session_service=session_service,
                genai_client=genai_client,
                model_factory=lambda name, _client: FakeStudentLlm(
                    model=name,
                    reply_chunks=["Quick reply!"],
                    tracker=CallTracker(),
                ),
            )
        )
        try:
            with patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)):
                events = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-lat",
                            user_id=1,
                            scenario_id=1,
                            turn_id="lat-1",
                            teacher_text="Who wants to build on that idea?",
                        )
                    )
                ]
            resp = next(e for e in events if e.type == TurnStreamEventType.STUDENT_RESPONSE)
            tel = resp.payload["telemetry"]
            assert tel["router_ms"] >= 180.0
            assert tel["student_ttft_ms"] < tel["router_ms"]
            assert tel["student_total_ms"] < tel["router_ms"]
        finally:
            await session_service.db_engine.dispose()

    async def test_student_agent_uses_static_instruction_and_survives_latex_braces(self):
        session_service = await _make_sqlite_session_service()
        real_students = load_seed_student_profiles("Systems of Linear Equations")
        latex_students = (
            replace(real_students[0], objective=real_students[0].objective + r" Compare \frac{x}{2} and {slope}."),
            real_students[1],
            real_students[2],
        )
        snapshot = _make_snapshot(
            students=latex_students,
            representation_rules=r"Write fractions like \frac{y}{x} and slope {m}.",
        )
        recorder = _RequestRecorder()
        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=MagicMock(),
                session_service=session_service,
                genai_client=make_mock_genai_client(),
                model_factory=lambda name, _client: _RecordingStudentLlm(
                    model=name,
                    reply_chunks=["I flipped the slope."],
                    tracker=CallTracker(),
                    recorder=recorder,
                ),
            )
        )
        try:
            with patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)):
                _ = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-latex",
                            user_id=1,
                            scenario_id=1,
                            turn_id="turn-latex",
                            teacher_text="Ash, explain your line.",
                            target_agent_id="student_1_ash",
                        )
                    )
                ]
            assert len(recorder.system_instructions) == 1
            assert r"\frac{x}{2}" in recorder.system_instructions[0]
            assert "{slope}" in recorder.system_instructions[0]
            assert r"\frac{y}{x}" in recorder.system_instructions[0]
            assert "Your internal name is" not in recorder.system_instructions[0]
            assert CLASSROOM_STUDENT_AGENT_NAME not in recorder.system_instructions[0]
        finally:
            await session_service.db_engine.dispose()

    async def test_unaddressed_turn_router_excludes_current_turn_and_handles_uuid_students(self):
        session_service = await _make_sqlite_session_service()
        real_students = load_seed_student_profiles("Systems of Linear Equations")
        uuid_students = tuple(replace(student, id=str(uuid.uuid4())) for student in real_students)
        ash_uuid, sage_uuid = uuid_students[0].id, uuid_students[1].id
        snapshot = _make_snapshot(students=uuid_students)
        genai_client = make_mock_genai_client(decision_choice=sage_uuid)
        recorder = _RequestRecorder()
        replies = iter(
            ["I used the opposite reciprocal slope.", "You don't need opposite reciprocals.", "Good point!"]
        )

        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=MagicMock(),
                session_service=session_service,
                genai_client=genai_client,
                model_factory=lambda name, _client: _RecordingStudentLlm(
                    model=name,
                    reply_chunks=[next(replies)],
                    tracker=CallTracker(),
                    recorder=recorder,
                ),
            )
        )
        try:
            with patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)):
                _ = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-uuid",
                            user_id=1,
                            scenario_id=1,
                            turn_id="t1",
                            teacher_text="Ash, share your line.",
                        )
                    )
                ]
                turn_2_text = "Who can add on to what Ash just said?"
                _ = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-uuid",
                            user_id=1,
                            scenario_id=1,
                            turn_id="t2",
                            teacher_text=turn_2_text,
                        )
                    )
                ]
                _ = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-uuid",
                            user_id=1,
                            scenario_id=1,
                            turn_id="t3",
                            teacher_text="Ash, what do you think now?",
                            target_agent_id=ash_uuid,
                        )
                    )
                ]

            genai_client.aio.decisions.create.assert_awaited_once()
            router_input = genai_client.aio.decisions.create.call_args.kwargs["input"]
            recent_block, latest_block = router_input.split("Teacher latest utterance:", maxsplit=1)
            assert turn_2_text not in recent_block
            assert turn_2_text in latest_block
            assert "[Ash]: I used the opposite reciprocal slope." in recent_block
            assert ash_uuid not in recent_block

            # Sage saw clean [Ash]: ... without UUID or ADK fencing.
            sage_context = "\n".join(recorder.contents_per_call[1])
            assert "[Ash]: I used the opposite reciprocal slope." in sage_context
            assert ash_uuid not in sage_context
            assert "BEGIN_QUOTED_AGENT_CONTENT" not in sage_context

            # Ash on turn 3 sees its own prior turn as model role and Sage as [Sage]: ...
            ash_turn_3 = recorder.contents_per_call[2]
            assert "model:I used the opposite reciprocal slope." in ash_turn_3
            assert "user:[Sage]: You don't need opposite reciprocals." in ash_turn_3
            assert sage_uuid not in "\n".join(ash_turn_3)
        finally:
            await session_service.db_engine.dispose()

    async def test_empty_or_thought_only_student_reply_uses_safe_fallback(self):
        session_service = await _make_sqlite_session_service()
        snapshot = _make_snapshot()
        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=MagicMock(),
                session_service=session_service,
                genai_client=make_mock_genai_client(),
                model_factory=lambda name, _client: _ThoughtOnlyLlm(
                    model=name,
                    reply_chunks=[],
                    tracker=CallTracker(),
                ),
            )
        )
        try:
            with patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)):
                events = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-empty",
                            user_id=1,
                            scenario_id=1,
                            turn_id="empty-1",
                            teacher_text="Ash, explain?",
                            target_agent_id="student_1_ash",
                        )
                    )
                ]
            resp = next(e for e in events if e.type == TurnStreamEventType.STUDENT_RESPONSE)
            assert resp.payload["text"].strip() != ""
            assert "hidden reasoning" not in resp.payload["text"]

            # Persisted ADK event must also contain the fallback text so reload & next turn preserve it.
            session = await session_service.get_session(app_name=ADK_APP_NAME, user_id="1", session_id="run-empty")
            assert session is not None
            model_events = [ev for ev in session.events if ev.author != "user"]
            assert len(model_events) == 1
            persisted_text = "".join(
                p.text for p in (model_events[0].content.parts if model_events[0].content else []) if p.text
            )
            assert persisted_text == resp.payload["text"]
        finally:
            await session_service.db_engine.dispose()

    async def test_aborted_turn_truncation_never_starts_prompt_with_model_role(self):
        session_service = await _make_sqlite_session_service()
        snapshot = _make_snapshot()
        recorder = _RequestRecorder()
        tracker = CallTracker()
        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=MagicMock(),
                session_service=session_service,
                genai_client=make_mock_genai_client(),
                model_factory=lambda name, _client: _RecordingStudentLlm(
                    model=name,
                    reply_chunks=["Fresh reply."],
                    tracker=tracker,
                    recorder=recorder,
                ),
            )
        )
        try:
            session = await session_service.create_session(app_name=ADK_APP_NAME, user_id="1", session_id="run-trunc")
            await session_service.append_event(
                session,
                Event(
                    invocation_id="inv-1",
                    author="user",
                    content=types.Content(role="user", parts=[types.Part(text="Turn 1 Q")]),
                ),
            )
            await session_service.append_event(
                session,
                Event(
                    invocation_id="inv-1",
                    author=CLASSROOM_STUDENT_AGENT_NAME,
                    content=types.Content(role="model", parts=[types.Part(text="Turn 1 Ash")]),
                    custom_metadata={"selected_student_id": "student_1_ash", "student_name": "Ash"},
                ),
            )
            # Simulated failed turn that persisted only the user event, shifting event parity.
            await session_service.append_event(
                session,
                Event(
                    invocation_id="inv-2",
                    author="user",
                    content=types.Content(role="user", parts=[types.Part(text="Turn 2 aborted")]),
                ),
            )
            await session_service.append_event(
                session,
                Event(
                    invocation_id="inv-3",
                    author="user",
                    content=types.Content(role="user", parts=[types.Part(text="Turn 3 Q")]),
                ),
            )
            await session_service.append_event(
                session,
                Event(
                    invocation_id="inv-3",
                    author=CLASSROOM_STUDENT_AGENT_NAME,
                    content=types.Content(role="model", parts=[types.Part(text="Turn 3 Sage")]),
                    custom_metadata={"selected_student_id": "student_2_sage", "student_name": "Sage"},
                ),
            )

            with (
                patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)),
                patch.object(settings, "ADK_MAX_HISTORY_EVENTS", 4),
            ):
                _ = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-trunc",
                            user_id=1,
                            scenario_id=1,
                            turn_id="turn-4",
                            teacher_text="Ash, what do you think now?",
                            target_agent_id="student_1_ash",
                        )
                    )
                ]

            assert recorder.contents_per_call
            assert recorder.contents_per_call[0][0].startswith("user:")
            assert all("Turn 1 Ash" not in entry for entry in recorder.contents_per_call[0])
        finally:
            await session_service.db_engine.dispose()

    async def test_configured_gemini_streaming_path_and_non_stop_warning(self):
        session_service = await _make_sqlite_session_service()
        snapshot = _make_snapshot()
        fake_client = MagicMock(spec=genai.Client)
        fake_client.vertexai = True
        fake_client.aio = MagicMock()
        fake_client.aio.models = MagicMock()

        async def _fake_stream(**_kwargs):
            async def _gen():
                yield types.GenerateContentResponse(
                    candidates=[
                        types.Candidate(
                            content=types.Content(role="model", parts=[types.Part(text="reasoning", thought=True)])
                        )
                    ]
                )
                yield types.GenerateContentResponse(
                    candidates=[
                        types.Candidate(content=types.Content(role="model", parts=[types.Part(text="I flipped ")]))
                    ]
                )
                yield types.GenerateContentResponse(
                    candidates=[
                        types.Candidate(
                            content=types.Content(role="model", parts=[types.Part(text="the slope.")]),
                            finish_reason=types.FinishReason.MAX_TOKENS,
                        )
                    ],
                    usage_metadata=types.GenerateContentResponseUsageMetadata(
                        prompt_token_count=88,
                        candidates_token_count=9,
                        thoughts_token_count=14,
                        cached_content_token_count=44,
                    ),
                )

            return _gen()

        fake_client.aio.models.generate_content_stream = AsyncMock(side_effect=_fake_stream)
        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=MagicMock(),
                session_service=session_service,
                genai_client=fake_client,
            )
        )
        try:
            with (
                patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)),
                patch("app.core.adk.orchestrator.logger.warning") as mock_warn,
            ):
                events = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-real-gemini",
                            user_id=1,
                            scenario_id=1,
                            turn_id="turn-real-1",
                            teacher_text="Ash, explain?",
                            target_agent_id="student_1_ash",
                        )
                    )
                ]
            deltas = [e.payload["delta"] for e in events if e.type == TurnStreamEventType.STUDENT_TEXT_DELTA]
            assert deltas == ["I flipped ", "the slope."]
            resp = next(e for e in events if e.type == TurnStreamEventType.STUDENT_RESPONSE)
            assert resp.payload["text"] == "I flipped the slope."
            assert resp.payload["telemetry"]["prompt_tokens"] == 88
            assert resp.payload["telemetry"]["completion_tokens"] == 9
            assert resp.payload["telemetry"]["thoughts_tokens"] == 14
            assert resp.payload["telemetry"]["cached_tokens"] == 44
            assert any(call.args and call.args[0] == "adk_model_event_non_stop" for call in mock_warn.call_args_list)
        finally:
            await session_service.db_engine.dispose()

    async def test_orchestrator_closes_runner_on_completion_and_early_abort(self):
        session_service = await _make_sqlite_session_service()
        snapshot = _make_snapshot()
        orchestrator = ADKClassroomOrchestrator(
            ADKOrchestratorDeps(
                database_service=MagicMock(),
                session_service=session_service,
                genai_client=make_mock_genai_client(),
                model_factory=lambda name, _client: FakeStudentLlm(
                    model=name,
                    reply_chunks=["Hello!"],
                    tracker=CallTracker(),
                ),
            )
        )
        close_spy = AsyncMock(wraps=Runner.close)
        try:
            with (
                patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)),
                patch.object(Runner, "close", autospec=True, side_effect=close_spy),
            ):
                events = [
                    e
                    async for e in orchestrator.stream_turn(
                        TurnRequest(
                            run_id="run-close",
                            user_id=7,
                            scenario_id=1,
                            turn_id="turn-close",
                            teacher_text="Ash, hi?",
                        )
                    )
                ]
                assert events[-1].type == TurnStreamEventType.DONE
                assert close_spy.await_count == 1

                stream = orchestrator.stream_turn(
                    TurnRequest(
                        run_id="run-close",
                        user_id=7,
                        scenario_id=1,
                        turn_id="turn-abort",
                        teacher_text="Ash, second?",
                    )
                )
                first_event = await stream.__anext__()
                assert first_event.type == TurnStreamEventType.STUDENT_TEXT_DELTA
                await stream.aclose()
                assert close_spy.await_count == 2
        finally:
            await session_service.db_engine.dispose()

    def test_build_vertex_client_configures_http_timeout_and_retries(self):
        with patch("app.core.adk.models.genai.Client") as mock_client_cls:
            build_vertex_client(project="test-proj", location="us-central1")
            kwargs = mock_client_cls.call_args.kwargs
            assert kwargs["vertexai"] is True
            http_opts = kwargs["http_options"]
            assert http_opts is not None
            assert http_opts.timeout == settings.LLM_HTTP_TIMEOUT_MS
            assert http_opts.retry_options is not None
            assert http_opts.retry_options.attempts == settings.LLM_HTTP_RETRY_ATTEMPTS
