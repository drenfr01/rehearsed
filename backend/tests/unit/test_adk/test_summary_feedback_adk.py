"""Unit tests for ADK-backed unified summary feedback generation."""

import json

import pytest
from google.genai import types
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.adk.summary_feedback import (
    NO_SUMMARY_CONFIG_MESSAGE,
    SUMMARY_GENERATION_FAILED_MESSAGE,
    SessionSummaryRequest,
    generate_adk_summary_feedback,
)
from app.core.adk.types import InlineFeedbackEntry, SessionMessageEntry
from app.models.scenario import Scenario
from app.schemas.feedback import SummaryFeedbackResponse
from app.services.database import database_service
from tests.helpers.adk_fakes import make_mock_genai_client, seed_classroom

_VALID_SUMMARY_JSON = json.dumps(
    {
        "lesson_summary": "Teacher facilitated a discussion on linear systems.",
        "key_moments": "Asked Ash to justify opposite-reciprocal slopes.",
        "overall_feedback": "Strong questioning moves throughout.",
        "your_strengths": "Used wait time effectively.",
        "areas_for_growth": "Invite quieter students earlier.",
        "next_steps": "Try turn-and-talk before whole-class sharing.",
        "celebration": "Great pivot to comparing representations!",
    }
)


@pytest.mark.unit
class TestGenerateAdkSummaryFeedback:
    """Verify DB thinking_level wiring, frozen snapshot support, parsing, and fallbacks."""

    async def test_generates_structured_summary_with_db_thinking_level(
        self,
        db_session: AsyncSession,
        test_user,
    ):
        scenario, run, _student = await seed_classroom(db_session, test_user, with_snapshot=True)
        client = make_mock_genai_client(_VALID_SUMMARY_JSON)
        request = SessionSummaryRequest(
            run_id=run.id,
            scenario_id=scenario.id,
            messages=[
                SessionMessageEntry(author="user", text="Why do those lines cross?"),
                SessionMessageEntry(
                    author="classroom_student",
                    text="Because their slopes differ.",
                    metadata={"selected_student_id": "student_1_ash", "student_name": "Ash"},
                ),
            ],
            inline_feedback=[InlineFeedbackEntry(turn_id="t1", status="ready", items=["Great probe!"])],
            scenario_snapshot=run.scenario_snapshot,
            research_subject_id=run.research_subject_id,
            student_names={"student_1_ash": "Ash"},
        )

        result = await generate_adk_summary_feedback(
            request,
            database_service=database_service,
            client=client,
        )

        assert isinstance(result, SummaryFeedbackResponse)
        assert result.lesson_summary == "Teacher facilitated a discussion on linear systems."
        call_kwargs = client.aio.models.generate_content.call_args.kwargs
        assert call_kwargs["model"] == "gemini-helium"
        assert call_kwargs["config"].thinking_config.thinking_level == types.ThinkingLevel.MEDIUM
        assert "Ash: Because their slopes differ." in call_kwargs["contents"]
        assert "Great probe!" in call_kwargs["contents"]

    async def test_missing_summary_config_returns_fallback_message(self, db_session: AsyncSession):
        scenario = Scenario(
            name="No Summary Scenario",
            description="Desc",
            overview="Overview",
            system_instructions="Sys",
            initial_prompt="Init",
            teaching_objectives="Obj",
        )
        db_session.add(scenario)
        await db_session.commit()

        request = SessionSummaryRequest(
            run_id="run-2",
            scenario_id=scenario.id,
            messages=[],
            inline_feedback=[],
        )
        result = await generate_adk_summary_feedback(
            request,
            database_service=database_service,
            client=make_mock_genai_client(_VALID_SUMMARY_JSON),
        )
        assert result == NO_SUMMARY_CONFIG_MESSAGE

    async def test_api_and_invalid_json_errors_return_failure_message(
        self,
        db_session: AsyncSession,
        test_user,
    ):
        scenario, run, _student = await seed_classroom(db_session, test_user)
        request = SessionSummaryRequest(
            run_id=run.id,
            scenario_id=scenario.id,
            messages=[{"author": "user", "text": "Hi"}],
            inline_feedback=[],
        )

        api_fail = await generate_adk_summary_feedback(
            request,
            database_service=database_service,
            client=make_mock_genai_client(raise_error=RuntimeError("boom")),
        )
        assert api_fail == SUMMARY_GENERATION_FAILED_MESSAGE

        bad_json = await generate_adk_summary_feedback(
            request,
            database_service=database_service,
            client=make_mock_genai_client("{not-json"),
        )
        assert bad_json == SUMMARY_GENERATION_FAILED_MESSAGE
