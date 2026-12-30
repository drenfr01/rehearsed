"""Unit and integration tests for the PR 6g full-stack E2E server harness."""

import json
from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest
from google.adk.models.llm_request import LlmRequest
from google.adk.sessions import InMemorySessionService
from google.genai import decisions as genai_decisions
from google.genai import types
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import Session, select

from app.api.v1.deps import (
    get_classroom_orchestrator,
    get_genai_client,
    get_summary_feedback_generator,
    get_text_to_speech_service,
)
from app.core.adk.inline_feedback import InlineFeedbackPayload
from app.core.limiter import limiter
from app.core.protocols import ClassroomOrchestrator, TextToSpeech
from app.main import app
from app.models.feedback import Feedback, FeedbackType
from app.models.user import User
from app.schemas.feedback import SummaryFeedbackResponse
from scripts.run_e2e_server import (
    E2E_USERS,
    E2EStubGenAiClient,
    E2EStubStudentLlm,
    E2EStubTextToSpeech,
    apply_e2e_dependency_overrides,
    seed_e2e_users,
    validate_e2e_environment,
)
from tests.helpers.adk_fakes import seed_real_classroom


class TestE2EEnvironmentSafety:
    """Ensure the E2E server refuses unsafe production or unconfigured DB targets."""

    def test_rejects_production_environment(self):
        with pytest.raises(RuntimeError, match="development or test"):
            validate_e2e_environment(app_env="production", database_url="postgresql://u:p@localhost/db")

    def test_rejects_staging_environment(self):
        with pytest.raises(RuntimeError, match="development or test"):
            validate_e2e_environment(app_env="staging", database_url="postgresql://u:p@localhost/db")

    def test_rejects_missing_database_url(self):
        with pytest.raises(RuntimeError, match="DATABASE_URL"):
            validate_e2e_environment(app_env="development", database_url="")

    def test_accepts_development_and_test_with_explicit_url(self):
        validate_e2e_environment(
            app_env="development",
            database_url="postgresql://postgres:postgres@localhost:5432/rehearsed_e2e",
        )
        validate_e2e_environment(
            app_env="test",
            database_url="postgresql://postgres:postgres@localhost:5432/rehearsed_e2e",
        )


@pytest.mark.asyncio
class TestE2EStubs:
    """Verify protocol compliance and deterministic outputs of E2E external boundary stubs."""

    async def test_stub_tts_satisfies_protocol_and_streams_pcm(self):
        tts = E2EStubTextToSpeech()
        assert isinstance(tts, TextToSpeech)

        async def _text_stream() -> AsyncIterator[str]:
            yield "Hello "
            yield "teacher."

        chunks = [
            chunk async for chunk in tts.synthesize_stream(prompt="p", text_stream=_text_stream(), voice_name="Kore")
        ]
        assert len(chunks) >= 2
        assert all(len(chunk) > 0 and len(chunk) % 2 == 0 for chunk in chunks)

        buffered = await tts.synthesize(prompt="p", text="Hello", voice_name="Kore")
        assert len(buffered) > 0

    async def test_stub_tts_and_inline_feedback_support_fault_injection(self):
        tts = E2EStubTextToSpeech()

        async def _fail_stream() -> AsyncIterator[str]:
            yield "Thinking about [E2E_FAIL_TTS], lines cross."

        with pytest.raises(RuntimeError, match="Simulated TTS failure"):
            _ = [
                chunk
                async for chunk in tts.synthesize_stream(prompt="p", text_stream=_fail_stream(), voice_name="Kore")
            ]

        client = E2EStubGenAiClient()
        with pytest.raises(RuntimeError, match="Simulated inline feedback failure"):
            await client.aio.models.generate_content(
                model="gemini-helium",
                contents="<LATEST_EXCHANGE>\nTeacher: [E2E_FAIL_FEEDBACK]\nAsh: Slopes differ.\n</LATEST_EXCHANGE>",
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=InlineFeedbackPayload,
                ),
            )

    async def test_stub_student_llm_streams_deltas_and_final_response(self):
        llm = E2EStubStudentLlm(model="gemini-helium")
        req = LlmRequest(
            model="gemini-helium",
            contents=[types.Content(role="user", parts=[types.Part(text="How do slopes compare?")])],
            config=types.GenerateContentConfig(
                system_instruction="You are an 8th-grade student named Sage sharing your thinking."
            ),
        )
        responses = [resp async for resp in llm.generate_content_async(req, stream=True)]
        partials = [r for r in responses if r.partial]
        finals = [r for r in responses if not r.partial]
        assert len(partials) >= 2
        assert len(finals) == 1
        assert finals[0].turn_complete is True
        combined = "".join(
            p.content.parts[0].text for p in partials if p.content and p.content.parts and p.content.parts[0].text
        )
        final_text = finals[0].content.parts[0].text if finals[0].content and finals[0].content.parts else ""
        assert combined == final_text
        assert "How do slopes compare?" in final_text

    async def test_stub_genai_decisions_routes_unspoken_student(self):
        client = E2EStubGenAiClient()
        question = genai_decisions.ChoiceQuestion(
            type="choice",
            instructions="Pick student",
            criteria={
                "student_1_ash": "Name: Ash. Solution: perpendicular slope.",
                "student_2_sage": "Name: Sage. Solution: same y-intercept.",
            },
        )
        first = await client.aio.decisions.create(
            model="gemini-decision-2",
            input="Recent conversation:\n- (start of lesson)\n\nTeacher latest utterance:\nWho wants to start?",
            questions={"answering_student": question},
        )
        assert first.answers is not None
        assert first.answers["answering_student"].choice == "student_1_ash"

        second = await client.aio.decisions.create(
            model="gemini-decision-2",
            input="Recent conversation:\n- Teacher: Start\n- [Ash]: Opposite reciprocal.\n\nTeacher latest utterance:\nCan someone else add on?",
            questions={"answering_student": question},
        )
        assert second.answers is not None
        assert second.answers["answering_student"].choice == "student_2_sage"

    async def test_stub_genai_generate_content_handles_enum_inline_voice_and_summary(self):
        client = E2EStubGenAiClient()

        enum_resp = await client.aio.models.generate_content(
            model="gemini-helium",
            contents="Pick student",
            config=types.GenerateContentConfig(
                response_mime_type="text/x.enum",
                response_schema=types.Schema(type=types.Type.STRING, enum=["student_1_ash", "student_2_sage"]),
            ),
        )
        assert enum_resp.text == "student_1_ash"

        inline_resp = await client.aio.models.generate_content(
            model="gemini-helium",
            contents="<LATEST_EXCHANGE>\nTeacher: Why?\nAsh: Slopes differ.\n</LATEST_EXCHANGE>",
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=InlineFeedbackPayload,
            ),
        )
        parsed_inline = InlineFeedbackPayload.model_validate_json(inline_resp.text)
        assert len(parsed_inline.feedback_items) == 1

        voice_schema = types.Schema(
            type=types.Type.OBJECT,
            properties={
                "utterance_text": types.Schema(type=types.Type.STRING),
                "target_student_id": types.Schema(type=types.Type.STRING, enum=["student_1_ash"], nullable=True),
            },
            required=["utterance_text"],
        )
        voice_resp = await client.aio.models.generate_content(
            model="gemini-helium",
            contents=[types.Part.from_bytes(data=b"audio", mime_type="audio/webm"), types.Part(text="Transcribe")],
            config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=voice_schema),
        )
        parsed_voice = json.loads(voice_resp.text)
        assert parsed_voice["utterance_text"]
        assert parsed_voice["target_student_id"] == "student_1_ash"

        summary_resp = await client.aio.models.generate_content(
            model="gemini-helium",
            contents="Conversation transcript:\nTeacher: Explain slopes\nAsh: Different slopes cross.",
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=SummaryFeedbackResponse,
            ),
        )
        parsed_summary = SummaryFeedbackResponse.model_validate_json(summary_resp.text)
        assert parsed_summary.lesson_summary
        assert parsed_summary.celebration


class TestSeedE2EUsers:
    """Verify E2E user seeding is deterministic and idempotent."""

    def test_seed_e2e_users_idempotent(self, sync_db_session: Session):
        seed_e2e_users(sync_db_session)
        seed_e2e_users(sync_db_session)

        users = list(sync_db_session.exec(select(User)).all())
        by_email = {u.email: u for u in users}
        assert len(by_email) == len(E2E_USERS)
        for spec in E2E_USERS:
            user = by_email[spec.email]
            assert user.is_admin is spec.is_admin
            assert user.is_approved is spec.is_approved
            assert user.verify_password(spec.password)


@pytest.mark.integration
@pytest.mark.asyncio
class TestApplyE2EDependencyOverrides:
    """Verify E2E DI overrides power real /sessions turn SSE and summary-feedback routes."""

    async def test_overrides_execute_turn_and_summary_end_to_end(
        self,
        db_session: AsyncSession,
        test_user: User,
        authenticated_headers: dict[str, str],
    ):
        scenario, run, _agents = await seed_real_classroom(db_session, test_user)
        db_session.add(
            Feedback(
                feedback_type=FeedbackType.SUMMARY,
                scenario_id=scenario.id,
                objective="Summarize lesson",
                instructions="Provide concise strengths and growth areas.",
                constraints="Be supportive",
                context="Algebra",
            )
        )
        await db_session.commit()
        app.state.adk_session_service = InMemorySessionService()
        previous_overrides = dict(app.dependency_overrides)
        previous_limiter_enabled = limiter.enabled
        apply_e2e_dependency_overrides(app)
        try:
            assert limiter.enabled is False
            assert get_classroom_orchestrator in app.dependency_overrides
            assert get_text_to_speech_service in app.dependency_overrides
            assert get_summary_feedback_generator in app.dependency_overrides
            assert get_genai_client in app.dependency_overrides

            fake_request = SimpleNamespace(app=app)
            orch = app.dependency_overrides[get_classroom_orchestrator](fake_request)
            assert isinstance(orch, ClassroomOrchestrator)

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                turn_resp = await client.post(
                    f"/api/v1/sessions/{run.id}/turn",
                    headers=authenticated_headers,
                    json={"turn_id": "e2e-t1", "teacher_text": "Sage, how do we know the lines intersect?"},
                )
                assert turn_resp.status_code == 200
                assert "event: student_text_delta" in turn_resp.text
                assert "event: student_response" in turn_resp.text
                assert "event: student_audio_chunk" in turn_resp.text
                assert "event: inline_feedback" in turn_resp.text
                assert "event: done" in turn_resp.text

                summary_resp = await client.post(
                    f"/api/v1/sessions/{run.id}/summary-feedback",
                    headers=authenticated_headers,
                )
                assert summary_resp.status_code == 200
                payload = summary_resp.json()["summary_feedback"]
                assert payload["lesson_summary"]
                assert payload["key_moments"]

                live_summary_resp = await client.post(
                    "/api/v1/gemini-live/summary-feedback",
                    headers=authenticated_headers,
                    json={
                        "scenario_id": scenario.id,
                        "transcript": [
                            {"role": "user", "text": "Why do different slopes cross?"},
                            {"role": "agent", "text": "Because their rates of change differ."},
                        ],
                    },
                )
                assert live_summary_resp.status_code == 200
                live_payload = live_summary_resp.json()["summary_feedback"]
                assert live_payload["lesson_summary"]
                assert live_payload["celebration"]
        finally:
            limiter.enabled = previous_limiter_enabled
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous_overrides)
            app.state.adk_session_service = None
