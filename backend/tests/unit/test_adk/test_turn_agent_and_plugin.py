"""Self-contained unit tests for stateless ``ClassroomTurnAgent``, ``TurnMetadataPlugin``, and ``Runner`` lifecycle."""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.apps.app import App
from google.adk.events import Event
from google.adk.models.llm_request import LlmRequest
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

import app.core.adk.orchestrator as orchestrator_module
from app.core.adk.classroom_agent import (
    TurnMetadataPlugin,
    TurnStateKey,
    build_classroom_turn_agent,
)
from app.core.adk.orchestrator import ADK_APP_NAME, ADKClassroomOrchestrator, ADKOrchestratorDeps
from app.core.adk.types import AgentRuntimeConfig, ScenarioTurnSnapshot, StudentProfile
from app.core.domain import TurnRequest, TurnStreamEventType
from app.models.agent_llm_config import AgentType, ThinkingLevel
from tests.helpers.adk_fakes import CallTracker, FakeStudentLlm, make_mock_genai_client


def _make_snapshot(
    students: tuple[StudentProfile, ...] | None = None,
    *,
    feedback_enabled: bool = False,
) -> ScenarioTurnSnapshot:
    resolved_students = students or (
        StudentProfile(id="student_1_ash", name="Ash", objective="Explores slopes."),
        StudentProfile(id="student_2_sage", name="Sage", objective="Checks peers' reasoning."),
    )
    return ScenarioTurnSnapshot(
        scenario_id=1,
        scenario_name="Linear Systems",
        whiteboard_enabled=False,
        in_the_moment_feedback_enabled=feedback_enabled,
        students=resolved_students,
        agent_configs={
            AgentType.STUDENT_AGENT.value: AgentRuntimeConfig(
                model_name="gemini-helium",
                thinking_level=ThinkingLevel.LOW,
            ),
            AgentType.STUDENT_CHOICE_AGENT.value: AgentRuntimeConfig(
                model_name="gemini-helium",
                thinking_level=ThinkingLevel.MINIMAL,
            ),
        },
        research_subject_id="subj_test_0001",
        app_version="test-v1",
        prompt_template_version="p-v1",
    )


class _ContentsRecorder:
    """Mutable container immune to Pydantic list-field copying."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []


class _RecordingStudentLlm(FakeStudentLlm):
    """Fake student LLM that records outbound ``LlmRequest.contents`` for history assertions."""

    recorder: _ContentsRecorder

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False):
        snapshot: list[str] = []
        for content in llm_request.contents or []:
            texts = [part.text for part in (content.parts or []) if part.text]
            snapshot.append(f"{content.role}:{' '.join(texts)}")
        self.recorder.calls.append(snapshot)
        async for response in super().generate_content_async(llm_request, stream=stream):
            yield response


@pytest.mark.unit
class TestStatelessClassroomTurnAgentAndPlugin:
    """Verify registered ``sub_agents``, ``temp:*`` state isolation, plugin immutability, and runner cleanup."""

    def test_build_classroom_turn_agent_registers_all_students_and_is_stateless(self):
        colliding_students = (
            StudentProfile(id="student-a", name="Ash", objective="First"),
            StudentProfile(id="student/a", name="Sage", objective="Second"),
        )
        snapshot = _make_snapshot(students=colliding_students)
        tracker = CallTracker()

        turn_agent = build_classroom_turn_agent(
            snapshot=snapshot,
            genai_client=make_mock_genai_client(),
            model_factory=lambda name, _client: FakeStudentLlm(
                model=name,
                reply_chunks=["Hi."],
                tracker=tracker,
            ),
        )

        assert len(turn_agent.sub_agents) == 2
        agent_names = [agent.name for agent in turn_agent.sub_agents]
        assert len(set(agent_names)) == 2
        assert not hasattr(turn_agent, "last_routing")
        assert not hasattr(turn_agent, "last_history")
        assert not hasattr(turn_agent, "turn_id")
        assert not hasattr(turn_agent, "target_agent_id")

    async def test_multi_turn_cross_student_history_and_no_unknown_agent_warning(
        self,
        caplog: pytest.LogCaptureFixture,
    ):
        snapshot = _make_snapshot()
        tracker = CallTracker()
        recorded_by_model: list[_ContentsRecorder] = []

        def _model_factory(name: str, _client: object) -> _RecordingStudentLlm:
            recorder = _ContentsRecorder()
            recorded_by_model.append(recorder)
            reply = "Ash slope answer." if len(recorded_by_model) == 1 else "Sage critique."
            return _RecordingStudentLlm(
                model=name,
                reply_chunks=[reply],
                tracker=tracker,
                recorder=recorder,
            )

        turn_agent = build_classroom_turn_agent(
            snapshot=snapshot,
            genai_client=make_mock_genai_client(),
            model_factory=_model_factory,
        )
        session_service = InMemorySessionService()
        await session_service.create_session(app_name=ADK_APP_NAME, user_id="1", session_id="run-1")
        app = App(name=ADK_APP_NAME, root_agent=turn_agent, plugins=[TurnMetadataPlugin()])

        caplog.set_level(logging.WARNING)
        async with Runner(app=app, session_service=session_service) as runner:
            for turn_id, target_id, text in [
                ("turn-1", "student_1_ash", "Ash, what is the slope?"),
                ("turn-2", "student_2_sage", "Sage, respond to Ash."),
            ]:
                async for _ in runner.run_async(
                    user_id="1",
                    session_id="run-1",
                    new_message=types.Content(role="user", parts=[types.Part(text=text)]),
                    state_delta={
                        TurnStateKey.TURN_ID: turn_id,
                        TurnStateKey.TARGET_AGENT_ID: target_id,
                    },
                    run_config=RunConfig(streaming_mode=StreamingMode.SSE),
                ):
                    pass

        assert "unknown agent" not in caplog.text.lower()
        sage_contents = recorded_by_model[1].calls[0]
        joined_sage_context = "\n".join(sage_contents)
        assert "Ash, what is the slope?" in joined_sage_context
        assert "Ash slope answer." in joined_sage_context

        session = await session_service.get_session(app_name=ADK_APP_NAME, user_id="1", session_id="run-1")
        assert session is not None
        assert session.state == {}
        student_events = [event for event in session.events if event.author.startswith("student_")]
        assert len(student_events) == 2
        assert student_events[0].custom_metadata == {
            "parent_turn_id": "turn-1",
            "selected_student_id": "student_1_ash",
            "turn_status": "completed",
        }
        assert student_events[1].custom_metadata == {
            "parent_turn_id": "turn-2",
            "selected_student_id": "student_2_sage",
            "turn_status": "completed",
        }

    async def test_turn_metadata_plugin_does_not_mutate_input_event(self):
        plugin = TurnMetadataPlugin()
        original_metadata = {"existing_key": "keep"}
        event = Event(
            invocation_id="inv-1",
            author="student_1_ash",
            custom_metadata=original_metadata,
        )
        ctx = MagicMock()
        ctx.session.state = {
            TurnStateKey.TURN_ID: "turn-42",
            TurnStateKey.SELECTED_STUDENT_ID: "student_1_ash",
        }

        updated = await plugin.on_event_callback(invocation_context=ctx, event=event)

        assert updated is not None
        assert updated is not event
        assert event.custom_metadata == {"existing_key": "keep"}
        assert original_metadata == {"existing_key": "keep"}
        assert updated.custom_metadata == {
            "existing_key": "keep",
            "parent_turn_id": "turn-42",
            "selected_student_id": "student_1_ash",
            "turn_status": "completed",
        }

    async def test_orchestrator_closes_runner_on_completion_and_error(self):
        assert not hasattr(orchestrator_module, "_build_model_armor_plugins")

        snapshot = _make_snapshot()
        session_service = InMemorySessionService()
        deps = ADKOrchestratorDeps(
            database_service=MagicMock(),
            session_service=session_service,
            genai_client=make_mock_genai_client(),
            model_armor_template="",
            model_factory=lambda name, _client: FakeStudentLlm(
                model=name,
                reply_chunks=["Hello!"],
                tracker=CallTracker(),
            ),
        )
        orchestrator = ADKClassroomOrchestrator(deps)
        request = TurnRequest(
            run_id="run-close",
            user_id=7,
            scenario_id=1,
            turn_id="turn-close",
            teacher_text="Ash, hi?",
        )

        close_spy = AsyncMock(wraps=Runner.close)
        with (
            patch("app.core.adk.orchestrator.load_turn_snapshot", AsyncMock(return_value=snapshot)),
            patch.object(Runner, "close", autospec=True, side_effect=close_spy),
        ):
            events = [event async for event in orchestrator.stream_turn(request)]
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
