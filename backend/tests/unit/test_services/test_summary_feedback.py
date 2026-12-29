"""Unit tests for summary feedback service."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.schemas.graph import SummaryFeedbackResponse
from app.services.summary_feedback import generate_summary_feedback, load_summary_feedback_inputs


def _mock_uow(feedback_config, model_name=None):
    """Build a fake UnitOfWork object exposing async feedback and config repos."""
    uow = MagicMock()
    uow.feedback.get_feedback_by_type = AsyncMock(return_value=feedback_config)
    uow.agent_llm_config.get_model_name_for_agent = AsyncMock(return_value=model_name)
    return uow


@pytest.fixture
def mock_feedback_config():
    fb = MagicMock()
    fb.objective = "Evaluate the teacher"
    fb.instructions = "Give constructive feedback"
    fb.constraints = "Be concise"
    fb.context = "Middle school classroom"
    fb.output_format = "JSON"
    return fb


@pytest.fixture
def sample_conversation():
    return [
        {"role": "user", "text": "Hello class, today we'll discuss fractions."},
        {"role": "agent", "text": "That sounds interesting, teacher!"},
        {"role": "user", "text": "Can you tell me what 1/2 + 1/4 is?"},
        {"role": "agent", "text": "I think it's 3/4."},
    ]


@pytest.fixture
def mock_summary_response():
    return SummaryFeedbackResponse(
        lesson_summary="The teacher discussed fractions with the student.",
        key_moments="Excellent questioning technique, good scaffolding",
        overall_feedback="The teacher performed well overall.",
        your_strengths="Clear explanations and patience",
        areas_for_growth="Could provide more examples",
        next_steps="Try more open-ended questions",
        celebration="Great job keeping the student engaged!",
    )


@pytest.mark.unit
class TestLoadSummaryFeedbackInputs:
    """Test load_summary_feedback_inputs helper."""

    async def test_returns_config_and_resolved_model(self, mock_feedback_config):
        uow = _mock_uow(mock_feedback_config, model_name="gemini-4-carbon")
        feedback, model_name = await load_summary_feedback_inputs(uow, 1)

        assert feedback is mock_feedback_config
        assert model_name == "gemini-4-carbon"
        uow.feedback.get_feedback_by_type.assert_called_once_with("summary", 1)
        uow.agent_llm_config.get_model_name_for_agent.assert_called_once_with("summary_feedback")

    async def test_falls_back_to_default_model_when_none(self, mock_feedback_config):
        uow = _mock_uow(mock_feedback_config, model_name=None)
        with patch("app.services.summary_feedback.settings") as mock_settings:
            mock_settings.LLM_MODEL = "gemini-4-hydrogen"
            feedback, model_name = await load_summary_feedback_inputs(uow, 1)

        assert feedback is mock_feedback_config
        assert model_name == "gemini-4-hydrogen"

    async def test_falls_back_to_default_model_on_sqlalchemy_error(self, mock_feedback_config):
        uow = _mock_uow(mock_feedback_config)
        uow.agent_llm_config.get_model_name_for_agent = AsyncMock(side_effect=SQLAlchemyError("DB error"))
        with patch("app.services.summary_feedback.settings") as mock_settings:
            mock_settings.LLM_MODEL = "gemini-4-hydrogen"
            feedback, model_name = await load_summary_feedback_inputs(uow, 1)

        assert feedback is mock_feedback_config
        assert model_name == "gemini-4-hydrogen"


@pytest.mark.unit
class TestGenerateSummaryFeedback:
    """Test pure generate_summary_feedback function."""

    async def test_generate_summary_feedback_success(
        self, mock_feedback_config, sample_conversation, mock_summary_response
    ):
        with patch("app.services.summary_feedback.create_chat_llm") as mock_factory:
            mock_chain = AsyncMock()
            mock_chain.ainvoke = AsyncMock(return_value={"parsed": mock_summary_response, "raw": ""})
            mock_llm_instance = MagicMock()
            mock_llm_instance.with_structured_output.return_value = mock_chain
            mock_factory.return_value = mock_llm_instance

            result = await generate_summary_feedback(
                mock_feedback_config,
                sample_conversation,
                model_name="gemini-4-carbon",
            )

            assert isinstance(result, SummaryFeedbackResponse)
            assert result.lesson_summary == mock_summary_response.lesson_summary
            mock_factory.assert_called_once_with("gemini-4-carbon")

    async def test_generate_summary_feedback_no_feedback_config(self, sample_conversation):
        result = await generate_summary_feedback(None, sample_conversation)
        assert isinstance(result, str)
        assert "No summary feedback configured" in result

    async def test_generate_summary_feedback_llm_parse_failure(self, mock_feedback_config, sample_conversation):
        with patch("app.services.summary_feedback.create_chat_llm") as mock_factory:
            mock_chain = AsyncMock()
            mock_chain.ainvoke = AsyncMock(return_value={"parsed": None, "raw": "invalid output"})
            mock_llm_instance = MagicMock()
            mock_llm_instance.with_structured_output.return_value = mock_chain
            mock_factory.return_value = mock_llm_instance

            result = await generate_summary_feedback(mock_feedback_config, sample_conversation)
            assert isinstance(result, str)
            assert "Could not generate summary feedback" in result

    async def test_generate_summary_feedback_filters_empty_messages(self, mock_feedback_config, mock_summary_response):
        conversation_with_empty = [
            {"role": "user", "text": "Hello"},
            {"role": "agent", "text": ""},
            {"role": "user", "text": ""},
            {"role": "agent", "text": "Hi there"},
        ]
        with patch("app.services.summary_feedback.create_chat_llm") as mock_factory:
            mock_chain = AsyncMock()
            mock_chain.ainvoke = AsyncMock(return_value={"parsed": mock_summary_response, "raw": ""})
            mock_llm_instance = MagicMock()
            mock_llm_instance.with_structured_output.return_value = mock_chain
            mock_factory.return_value = mock_llm_instance

            result = await generate_summary_feedback(mock_feedback_config, conversation_with_empty)
            assert isinstance(result, SummaryFeedbackResponse)
            assert len(mock_chain.ainvoke.call_args[0][0]) == 3

    async def test_generate_summary_feedback_uses_provided_llm(
        self, mock_feedback_config, sample_conversation, mock_summary_response
    ):
        mock_chain = AsyncMock()
        mock_chain.ainvoke = AsyncMock(return_value={"parsed": mock_summary_response, "raw": ""})
        mock_llm = MagicMock()
        mock_llm.with_structured_output.return_value = mock_chain

        with patch("app.services.summary_feedback.create_chat_llm") as mock_factory:
            result = await generate_summary_feedback(mock_feedback_config, sample_conversation, llm=mock_llm)

        assert isinstance(result, SummaryFeedbackResponse)
        mock_factory.assert_not_called()
