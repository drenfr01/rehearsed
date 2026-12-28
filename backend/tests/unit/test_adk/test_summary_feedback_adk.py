"""Unit tests for ADK-backed unified summary feedback generation."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from google import genai
from google.genai import types
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.adk.summary_feedback import (
    NO_SUMMARY_CONFIG_MESSAGE,
    SUMMARY_GENERATION_FAILED_MESSAGE,
    SessionSummaryRequest,
    generate_adk_summary_feedback,
)
from app.models.agent_llm_config import AgentLlmConfig, AgentType, ThinkingLevel
from app.models.feedback import Feedback, FeedbackType
from app.models.llm_model import LlmModel
from app.models.scenario import Scenario
from app.schemas.graph import SummaryFeedbackResponse
from app.services.database import database_service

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


def _mock_client(*, text: str | None = None, raise_error: Exception | None = None) -> MagicMock:
    """Create a mocked ``genai.Client`` for summary feedback calls."""
    client = MagicMock(spec=genai.Client)
    client.aio = MagicMock()
    client.aio.models = MagicMock()
    if raise_error is not None:
        client.aio.models.generate_content = AsyncMock(side_effect=raise_error)
    else:
        client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text=text))
    return client


async def _seed_summary_config(db_session: AsyncSession) -> Scenario:
    """Create a scenario with a summary feedback config and medium thinking_level."""
    llm_model = LlmModel(name="gemini-helium", is_active=True)
    db_session.add(llm_model)
    await db_session.flush()

    db_session.add(
        AgentLlmConfig(
            agent_type=AgentType.SUMMARY_FEEDBACK,
            llm_model_id=llm_model.id,
            thinking_level=ThinkingLevel.MEDIUM,
        )
    )
    scenario = Scenario(
        name="Summary Test Scenario",
        description="Desc",
        overview="Overview",
        system_instructions="Sys",
        initial_prompt="Init",
        teaching_objectives="Obj",
    )
    db_session.add(scenario)
    await db_session.flush()

    db_session.add(
        Feedback(
            feedback_type=FeedbackType.SUMMARY,
            scenario_id=scenario.id,
            objective="Evaluate lesson",
            instructions="Summarize teacher moves",
            constraints="Stay constructive",
            context="Middle school math",
        )
    )
    await db_session.commit()
    return scenario


@pytest.mark.unit
class TestGenerateAdkSummaryFeedback:
    """Verify DB thinking_level wiring, parsing, and fallback handling."""

    async def test_generates_structured_summary_with_db_thinking_level(self, db_session: AsyncSession):
        scenario = await _seed_summary_config(db_session)
        client = _mock_client(text=_VALID_SUMMARY_JSON)
        request = SessionSummaryRequest(
            run_id="run-1",
            scenario_id=scenario.id,
            messages=[
                {"author": "user", "text": "Why do those lines cross?"},
                {"author": "student_1_ash", "text": "Because their slopes differ."},
            ],
            inline_feedback=[{"turn_id": "t1", "status": "ready", "items": ["Great probe!"]}],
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
            client=_mock_client(text=_VALID_SUMMARY_JSON),
        )
        assert result == NO_SUMMARY_CONFIG_MESSAGE

    async def test_api_and_invalid_json_errors_return_failure_message(self, db_session: AsyncSession):
        scenario = await _seed_summary_config(db_session)
        request = SessionSummaryRequest(
            run_id="run-3",
            scenario_id=scenario.id,
            messages=[{"author": "user", "text": "Hi"}],
            inline_feedback=[],
        )

        api_fail = await generate_adk_summary_feedback(
            request,
            database_service=database_service,
            client=_mock_client(raise_error=RuntimeError("boom")),
        )
        assert api_fail == SUMMARY_GENERATION_FAILED_MESSAGE

        bad_json = await generate_adk_summary_feedback(
            request,
            database_service=database_service,
            client=_mock_client(text="{not-json"),
        )
        assert bad_json == SUMMARY_GENERATION_FAILED_MESSAGE
