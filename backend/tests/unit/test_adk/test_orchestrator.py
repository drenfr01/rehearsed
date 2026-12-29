"""Unit tests for ``ADKClassroomOrchestrator`` streaming turns, compaction, and snapshots."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from google.adk.sessions import InMemorySessionService
from google.adk.sessions.base_session_service import GetSessionConfig
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.adk.orchestrator import ADK_APP_NAME, ADKClassroomOrchestrator, ADKOrchestratorDeps
from app.core.domain import TurnRequest, TurnStreamEventType
from app.core.protocols import ClassroomOrchestrator
from app.core.tasks import BackgroundTaskRegistry
from app.models.simulation import InlineFeedbackStatus
from app.models.user import User
from app.services.database import database_service
from tests.helpers.adk_fakes import (
    CallTracker,
    FakeStudentLlm,
    make_mock_genai_client,
    seed_classroom,
    seed_real_classroom,
)


@pytest.mark.unit
class TestADKClassroomOrchestrator:
    """Behavioral tests for streaming turns, compaction, inline feedback, and snapshots."""

    def test_satisfies_classroom_orchestrator_protocol(self):
        deps = ADKOrchestratorDeps(
            database_service=database_service,
            session_service=InMemorySessionService(),
            genai_client=make_mock_genai_client(),
        )
        orchestrator = ADKClassroomOrchestrator(deps)
        assert isinstance(orchestrator, ClassroomOrchestrator)

    async def test_stream_turn_emits_deltas_response_feedback_and_done(
        self,
        db_session: AsyncSession,
        test_user: User,
    ):
        scenario, run, student = await seed_classroom(db_session, test_user)
        tracker = CallTracker()
        session_service = InMemorySessionService()
        registry = BackgroundTaskRegistry()

        deps = ADKOrchestratorDeps(
            database_service=database_service,
            session_service=session_service,
            genai_client=make_mock_genai_client(),
            task_registry=registry,
            model_factory=lambda name, _client: FakeStudentLlm(
                model=name,
                reply_chunks=["I flipped ", "the slope."],
                tracker=tracker,
            ),
        )
        orchestrator = ADKClassroomOrchestrator(deps)
        request = TurnRequest(
            run_id=run.id,
            user_id=test_user.id,
            scenario_id=scenario.id,
            turn_id="turn-1",
            teacher_text="Ash, why did your line cross once?",
        )

        events = [event async for event in orchestrator.stream_turn(request)]
        types_seen = [event.type for event in events]

        assert TurnStreamEventType.STUDENT_TEXT_DELTA in types_seen
        assert types_seen[-2:] == [TurnStreamEventType.INLINE_FEEDBACK, TurnStreamEventType.DONE]
        assert tracker.count == 1

        response_event = next(event for event in events if event.type == TurnStreamEventType.STUDENT_RESPONSE)
        assert response_event.payload["student_id"] == student.id
        assert response_event.payload["text"] == "I flipped the slope."
        assert response_event.payload["telemetry"]["router_ms"] == 0.0
        assert response_event.payload["telemetry"]["used_fast_path"] is True
        assert response_event.payload["telemetry"]["prompt_tokens"] == 42
        assert response_event.payload["telemetry"]["thoughts_tokens"] == 5

        feedback_event = next(event for event in events if event.type == TurnStreamEventType.INLINE_FEEDBACK)
        assert feedback_event.payload["items"] == ["Great probing question!"]

        async with database_service.unit_of_work() as uow:
            saved = await uow.simulation_sessions.get_inline_feedback(run.id, "turn-1")
        assert saved is not None
        assert saved.status == InlineFeedbackStatus.READY
        assert saved.feedback_items == ["Great probing question!"]

        snapshot = await orchestrator.get_session_snapshot(run.id, test_user.id)
        assert len(snapshot["inline_feedback"]) == 1
        assert all("Great probing question!" not in msg["text"] for msg in snapshot["messages"])
        student_msgs = [msg for msg in snapshot["messages"] if msg["author"] != "user"]
        assert len(student_msgs) == 1
        assert student_msgs[0]["metadata"] == {
            "parent_turn_id": "turn-1",
            "selected_student_id": student.id,
            "student_name": student.name,
            "turn_status": "completed",
        }
        stored_session = await session_service.get_session(
            app_name=ADK_APP_NAME,
            user_id=str(test_user.id),
            session_id=run.id,
        )
        assert stored_session is not None
        assert stored_session.state == {}

        get_spy = AsyncMock(wraps=session_service.get_session)
        with patch.object(session_service, "get_session", side_effect=get_spy):
            await orchestrator.clear_session(run.id, test_user.id)
        assert get_spy.call_args.kwargs["config"] == GetSessionConfig(num_recent_events=0)
        cleared = await orchestrator.get_session_snapshot(run.id, test_user.id)
        assert cleared["messages"] == []
        assert cleared["inline_feedback"] == []

    async def test_whiteboard_mode_suppresses_text_deltas(
        self,
        db_session: AsyncSession,
        test_user: User,
    ):
        scenario, run, _student = await seed_classroom(
            db_session,
            test_user,
            whiteboard_enabled=True,
            feedback_enabled=False,
        )
        deps = ADKOrchestratorDeps(
            database_service=database_service,
            session_service=InMemorySessionService(),
            genai_client=make_mock_genai_client(),
            model_factory=lambda name, _client: FakeStudentLlm(
                model=name,
                reply_chunks=["Checking ", "the board."],
                tracker=CallTracker(),
            ),
        )
        orchestrator = ADKClassroomOrchestrator(deps)
        request = TurnRequest(
            run_id=run.id,
            user_id=test_user.id,
            scenario_id=scenario.id,
            turn_id="turn-wb",
            teacher_text="Ash, check the graph.",
        )

        events = [event async for event in orchestrator.stream_turn(request)]
        types_seen = [event.type for event in events]
        assert TurnStreamEventType.STUDENT_TEXT_DELTA not in types_seen
        assert types_seen == [TurnStreamEventType.STUDENT_RESPONSE, TurnStreamEventType.DONE]

    async def test_llm_routed_turn_uses_generative_fallback_when_configured(
        self,
        db_session: AsyncSession,
        test_user: User,
    ):
        scenario, run, _agents = await seed_real_classroom(
            db_session,
            test_user,
            router_model_name="gemini-helium",
            feedback_enabled=False,
        )
        tracker = CallTracker()
        genai_client = make_mock_genai_client()
        genai_client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text="student_1_ash"))
        session_service = InMemorySessionService()

        deps = ADKOrchestratorDeps(
            database_service=database_service,
            session_service=session_service,
            genai_client=genai_client,
            model_factory=lambda name, _client: FakeStudentLlm(
                model=name,
                reply_chunks=["Good question!"],
                tracker=tracker,
            ),
        )
        orchestrator = ADKClassroomOrchestrator(deps)
        for idx in range(2):
            req = TurnRequest(
                run_id=run.id,
                user_id=test_user.id,
                scenario_id=scenario.id,
                turn_id=f"turn-c-{idx}",
                teacher_text="Who wants to explain why slopes differ?",
            )
            events = [event async for event in orchestrator.stream_turn(req)]
            resp = next(event for event in events if event.type == TurnStreamEventType.STUDENT_RESPONSE)
            assert resp.payload["telemetry"]["used_fast_path"] is False
        assert genai_client.aio.models.generate_content.await_count == 2
        assert tracker.count == 2

    async def test_synthetic_eval_run_without_simulation_session_row_skips_fk_feedback_crash(
        self,
        db_session: AsyncSession,
        test_user: User,
    ):
        scenario, _run, _agents = await seed_real_classroom(
            db_session,
            test_user,
            feedback_enabled=True,
        )
        deps = ADKOrchestratorDeps(
            database_service=database_service,
            session_service=InMemorySessionService(),
            genai_client=make_mock_genai_client(),
            model_factory=lambda name, _client: FakeStudentLlm(
                model=name,
                reply_chunks=["Slopes must differ."],
                tracker=CallTracker(),
            ),
        )
        orchestrator = ADKClassroomOrchestrator(deps)
        events = [
            e
            async for e in orchestrator.stream_turn(
                TurnRequest(
                    run_id="eval-no-db-row",
                    user_id=0,
                    scenario_id=scenario.id,
                    turn_id="eval-t1",
                    teacher_text="Ash, what do we know?",
                    target_agent_id="student_1_ash",
                )
            )
        ]
        types_seen = [e.type for e in events]
        assert TurnStreamEventType.STUDENT_RESPONSE in types_seen
        assert TurnStreamEventType.WARNING not in types_seen
        assert types_seen[-1] == TurnStreamEventType.DONE

    async def test_real_classroom_routes_with_decision_2_and_passes_display_names_to_inline_feedback(
        self,
        db_session: AsyncSession,
        test_user: User,
    ):
        scenario, run, _agents = await seed_real_classroom(
            db_session,
            test_user,
            scenario_name="Systems of Linear Equations",
            router_model_name="gemini-decision-2",
            feedback_enabled=True,
        )
        genai_client = make_mock_genai_client(
            json.dumps({"feedback_items": ["Great question connecting Ash and Sage!"]}),
            decision_choice="student_2_sage",
        )
        deps = ADKOrchestratorDeps(
            database_service=database_service,
            session_service=InMemorySessionService(),
            genai_client=genai_client,
            model_factory=lambda name, _client: FakeStudentLlm(
                model=name,
                reply_chunks=["Different slopes with the same y-intercept still cross once."],
                tracker=CallTracker(),
            ),
        )
        orchestrator = ADKClassroomOrchestrator(deps)

        # Turn 1: fast path to Ash
        turn_1 = TurnRequest(
            run_id=run.id,
            user_id=test_user.id,
            scenario_id=scenario.id,
            turn_id="real-t1",
            teacher_text="Ash, how did you make your second line?",
        )
        _ = [event async for event in orchestrator.stream_turn(turn_1)]

        # Turn 2: third-person mention of Ash -> routed via Gemini Decision 2 to Sage
        turn_2 = TurnRequest(
            run_id=run.id,
            user_id=test_user.id,
            scenario_id=scenario.id,
            turn_id="real-t2",
            teacher_text="Can someone else build on what Ash just said?",
        )
        events = [event async for event in orchestrator.stream_turn(turn_2)]
        resp = next(event for event in events if event.type == TurnStreamEventType.STUDENT_RESPONSE)
        assert resp.payload["student_id"] == "student_2_sage"
        assert resp.payload["student_name"] == "Sage"
        assert resp.payload["telemetry"]["used_fast_path"] is False
        genai_client.aio.decisions.create.assert_awaited_once()

        # Inline feedback prompt for Turn 2 must use display name "Ash:" rather than raw "student_1_ash:".
        inline_prompt = genai_client.aio.models.generate_content.call_args_list[-1].kwargs["contents"]
        assert "Ash:" in inline_prompt
        assert "student_1_ash" not in inline_prompt

    async def test_uses_frozen_run_snapshot_even_after_scenario_edit(
        self,
        db_session: AsyncSession,
        test_user: User,
    ):
        scenario, run, student = await seed_classroom(db_session, test_user, with_snapshot=True)
        scenario.name = "Mutated Live Name"
        student.name = "Mutated Student"
        db_session.add_all([scenario, student])
        await db_session.commit()

        deps = ADKOrchestratorDeps(
            database_service=database_service,
            session_service=InMemorySessionService(),
            genai_client=make_mock_genai_client(json.dumps({"feedback_items": ["Solid!"]})),
            model_factory=lambda name, _client: FakeStudentLlm(
                model=name,
                reply_chunks=["Original persona reply."],
                tracker=CallTracker(),
            ),
        )
        orchestrator = ADKClassroomOrchestrator(deps)
        request = TurnRequest(
            run_id=run.id,
            user_id=test_user.id,
            scenario_id=scenario.id,
            turn_id="turn-snap",
            teacher_text="Ash, explain?",
        )

        events = [event async for event in orchestrator.stream_turn(request)]
        resp = next(event for event in events if event.type == TurnStreamEventType.STUDENT_RESPONSE)
        assert resp.payload["student_name"] == "Ash"

    async def test_inline_feedback_transient_http_error_emits_warning_not_crash(
        self,
        db_session: AsyncSession,
        test_user: User,
    ):
        scenario, run, _student = await seed_classroom(db_session, test_user)
        deps = ADKOrchestratorDeps(
            database_service=database_service,
            session_service=InMemorySessionService(),
            genai_client=make_mock_genai_client(raise_error=httpx.ConnectTimeout("timeout")),
            model_factory=lambda name, _client: FakeStudentLlm(
                model=name,
                reply_chunks=["Got it!"],
                tracker=CallTracker(),
            ),
        )
        orchestrator = ADKClassroomOrchestrator(deps)
        request = TurnRequest(
            run_id=run.id,
            user_id=test_user.id,
            scenario_id=scenario.id,
            turn_id="turn-warn",
            teacher_text="Ash, try again.",
        )

        events = [event async for event in orchestrator.stream_turn(request)]
        types_seen = [event.type for event in events]

        assert TurnStreamEventType.STUDENT_RESPONSE in types_seen
        assert TurnStreamEventType.WARNING in types_seen
        assert types_seen[-1] == TurnStreamEventType.DONE

        async with database_service.unit_of_work() as uow:
            saved = await uow.simulation_sessions.get_inline_feedback(run.id, "turn-warn")
        assert saved is not None
        assert saved.status == InlineFeedbackStatus.FAILED
        assert saved.feedback_items == []

    async def test_inline_feedback_timeout_emits_warning_event(
        self,
        db_session: AsyncSession,
        test_user: User,
    ):
        scenario, run, _student = await seed_classroom(db_session, test_user)
        genai_client = make_mock_genai_client()

        async def _slow_feedback(**_kwargs):
            await asyncio.sleep(0.2)
            return SimpleNamespace(text=json.dumps({"feedback_items": ["Late note."]}))

        genai_client.aio.models.generate_content = AsyncMock(side_effect=_slow_feedback)
        registry = BackgroundTaskRegistry()
        deps = ADKOrchestratorDeps(
            database_service=database_service,
            session_service=InMemorySessionService(),
            genai_client=genai_client,
            task_registry=registry,
            model_factory=lambda name, _client: FakeStudentLlm(
                model=name,
                reply_chunks=["Quick answer."],
                tracker=CallTracker(),
            ),
        )
        orchestrator = ADKClassroomOrchestrator(deps)
        request = TurnRequest(
            run_id=run.id,
            user_id=test_user.id,
            scenario_id=scenario.id,
            turn_id="turn-timeout",
            teacher_text="Ash, quick question?",
        )

        with patch("app.core.adk.orchestrator._INLINE_FEEDBACK_WAIT_SECONDS", 0.01):
            events = [event async for event in orchestrator.stream_turn(request)]

        warning = next(event for event in events if event.type == TurnStreamEventType.WARNING)
        assert warning.payload["code"] == "inline_feedback_timeout"
        assert events[-1].type == TurnStreamEventType.DONE
        await registry.drain(max_wait_seconds=2.0)
