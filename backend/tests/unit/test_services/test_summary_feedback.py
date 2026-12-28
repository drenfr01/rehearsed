"""Unit tests for the google.genai-backed summary feedback service."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from google import genai
from google.genai import types
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_llm_config import AgentLlmConfig, AgentType, ThinkingLevel
from app.models.feedback import Feedback, FeedbackType
from app.models.llm_model import LlmModel
from app.models.scenario import Scenario
from app.schemas.graph import SummaryFeedbackResponse
from app.services.summary_feedback import (
    NO_SUMMARY_CONFIG_MESSAGE,
    SUMMARY_GENERATION_FAILED_MESSAGE,
    generate_summary_feedback,
)

_SAMPLE_SUMMARY = json.dumps(
    {
        "lesson_summary": "Students discussed fractions.",
        "key_moments": "Asked students to compare halves.",
        "overall_feedback": "Clear questioning.",
        "your_strengths": "Encouraged justification.",
        "areas_for_growth": "Allow more wait time.",
        "next_steps": "Try partner talk.",
        "celebration": "Great engagement!",
    }
)


def _mock_client(*, text: str | None = None, raise_error: Exception | None = None) -> MagicMock:
    client = MagicMock(spec=genai.Client)
    client.aio = MagicMock()
    client.aio.models = MagicMock()
    if raise_error is not None:
        client.aio.models.generate_content = AsyncMock(side_effect=raise_error)
    else:
        client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text=text))
    return client


async def _seed_scenario_with_summary(db_session: AsyncSession) -> Scenario:
    model = LlmModel(name="gemini-helium", is_active=True)
    db_session.add(model)
    await db_session.flush()
    db_session.add(
        AgentLlmConfig(
            agent_type=AgentType.SUMMARY_FEEDBACK,
            llm_model_id=model.id,
            thinking_level=ThinkingLevel.MEDIUM,
        )
    )
    scenario = Scenario(
        name="Summary Service Scenario",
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
            objective="Evaluate",
            instructions="Summarize moves",
            constraints="Constructive",
            context="Math",
        )
    )
    await db_session.commit()
    return scenario


@pytest.mark.unit
class TestGenerateSummaryFeedback:
    """Verify google.genai summary feedback generation and fallbacks."""

    async def test_success_uses_db_model_and_thinking_level(self, db_session: AsyncSession):
        scenario = await _seed_scenario_with_summary(db_session)
        client = _mock_client(text=_SAMPLE_SUMMARY)

        result = await generate_summary_feedback(
            scenario.id,
            [
                {"role": "user", "text": "Why does 1/2 equal 2/4?"},
                {"role": "agent", "text": "Same amount of the whole."},
            ],
            client=client,
        )

        assert isinstance(result, SummaryFeedbackResponse)
        assert result.lesson_summary == "Students discussed fractions."
        kwargs = client.aio.models.generate_content.call_args.kwargs
        assert kwargs["model"] == "gemini-helium"
        assert kwargs["config"].thinking_config.thinking_level == types.ThinkingLevel.MEDIUM

    async def test_missing_config_returns_fallback_string(self, db_session: AsyncSession):
        scenario = Scenario(
            name="No Config",
            description="Desc",
            overview="Overview",
            system_instructions="Sys",
            initial_prompt="Init",
            teaching_objectives="Obj",
        )
        db_session.add(scenario)
        await db_session.commit()

        result = await generate_summary_feedback(scenario.id, [], client=_mock_client(text=_SAMPLE_SUMMARY))
        assert result == NO_SUMMARY_CONFIG_MESSAGE

    async def test_api_error_and_invalid_json_return_failure_string(self, db_session: AsyncSession):
        scenario = await _seed_scenario_with_summary(db_session)

        assert (
            await generate_summary_feedback(
                scenario.id,
                [{"role": "user", "text": "Hi"}],
                client=_mock_client(raise_error=RuntimeError("boom")),
            )
            == SUMMARY_GENERATION_FAILED_MESSAGE
        )
        assert (
            await generate_summary_feedback(
                scenario.id,
                [{"role": "user", "text": "Hi"}],
                client=_mock_client(text="{bad-json"),
            )
            == SUMMARY_GENERATION_FAILED_MESSAGE
        )
