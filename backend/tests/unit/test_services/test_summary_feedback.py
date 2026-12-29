"""Pure unit tests for the google.genai-backed summary feedback service."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google import genai
from google.genai import types
from sqlalchemy.exc import SQLAlchemyError

from app.models.agent_llm_config import AgentType, ThinkingLevel
from app.models.feedback import FeedbackType
from app.schemas.feedback import SummaryFeedbackResponse
from app.services.summary_feedback import (
    NO_SUMMARY_CONFIG_MESSAGE,
    SUMMARY_GENERATION_FAILED_MESSAGE,
    generate_summary_feedback,
    load_summary_feedback_inputs,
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


def _mock_uow(feedback, *, config_snapshot: dict | None = None, config_error: Exception | None = None) -> MagicMock:
    uow = MagicMock()
    uow.feedback.get_feedback_by_type = AsyncMock(return_value=feedback)
    if config_error is not None:
        uow.agent_llm_config.get_config_snapshot = AsyncMock(side_effect=config_error)
    else:
        uow.agent_llm_config.get_config_snapshot = AsyncMock(return_value=config_snapshot or {})
    return uow


@pytest.fixture
def mock_feedback_config() -> MagicMock:
    fb = MagicMock()
    fb.objective = "Evaluate the teacher"
    fb.instructions = "Give constructive feedback"
    fb.constraints = "Be concise"
    fb.context = "Middle school classroom"
    fb.output_format = "JSON"
    return fb


@pytest.mark.unit
class TestLoadSummaryFeedbackInputs:
    """Verify short-Tx config loading and safe fallbacks."""

    async def test_returns_config_model_and_thinking_level(self, mock_feedback_config):
        snapshot = {
            AgentType.SUMMARY_FEEDBACK.value: {
                "model_name": "gemini-4-carbon",
                "thinking_level": ThinkingLevel.HIGH.value,
            }
        }
        uow = _mock_uow(mock_feedback_config, config_snapshot=snapshot)

        feedback, model_name, thinking_level = await load_summary_feedback_inputs(uow, 7)

        assert feedback is mock_feedback_config
        assert model_name == "gemini-4-carbon"
        assert thinking_level is ThinkingLevel.HIGH
        uow.feedback.get_feedback_by_type.assert_awaited_once_with(FeedbackType.SUMMARY, 7)

    async def test_falls_back_on_sqlalchemy_error(self, mock_feedback_config):
        uow = _mock_uow(mock_feedback_config, config_error=SQLAlchemyError("db down"))
        with patch("app.services.summary_feedback.settings") as mock_settings:
            mock_settings.LLM_MODEL = "gemini-4-hydrogen"
            feedback, model_name, thinking_level = await load_summary_feedback_inputs(uow, 1)

        assert feedback is mock_feedback_config
        assert model_name == "gemini-4-hydrogen"
        assert thinking_level is ThinkingLevel.MEDIUM


@pytest.mark.unit
class TestGenerateSummaryFeedback:
    """Verify google.genai summary feedback generation and fallbacks without DB access."""

    async def test_success_uses_model_and_thinking_level(self, mock_feedback_config):
        client = _mock_client(text=_SAMPLE_SUMMARY)

        result = await generate_summary_feedback(
            mock_feedback_config,
            [
                {"role": "user", "text": "Why does 1/2 equal 2/4?"},
                {"role": "agent", "text": "Same amount of the whole."},
            ],
            model_name="gemini-helium",
            thinking_level=ThinkingLevel.LOW,
            client=client,
        )

        assert isinstance(result, SummaryFeedbackResponse)
        assert result.lesson_summary == "Students discussed fractions."
        kwargs = client.aio.models.generate_content.call_args.kwargs
        assert kwargs["model"] == "gemini-helium"
        assert kwargs["config"].thinking_config.thinking_level == types.ThinkingLevel.LOW

    async def test_missing_config_returns_fallback_string(self):
        client = _mock_client(text=_SAMPLE_SUMMARY)

        result = await generate_summary_feedback(None, [], client=client)

        assert result == NO_SUMMARY_CONFIG_MESSAGE
        client.aio.models.generate_content.assert_not_awaited()

    async def test_runtime_error_and_invalid_json_return_failure_string(self, mock_feedback_config):
        assert (
            await generate_summary_feedback(
                mock_feedback_config,
                [],
                client=_mock_client(raise_error=RuntimeError("boom")),
            )
            == SUMMARY_GENERATION_FAILED_MESSAGE
        )
        assert (
            await generate_summary_feedback(
                mock_feedback_config,
                [],
                client=_mock_client(text="not-json"),
            )
            == SUMMARY_GENERATION_FAILED_MESSAGE
        )
