"""Unit tests for ADK-backed unified summary feedback generation."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from google import genai
from google.genai import types
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.adk.summary_feedback import (
    NO_SUMMARY_CONFIG_MESSAGE,
    SUMMARY_GENERATION_FAILED_MESSAGE,
    SessionSummaryRequest,
    SummaryGenerationParams,
    generate_adk_summary_feedback,
    generate_summary_from_prompt,
)
from app.core.adk.types import InlineFeedbackEntry, SessionMessageEntry
from app.core.config import Settings
from app.models.agent_llm_config import ThinkingLevel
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

    def test_default_summary_max_output_tokens_leaves_headroom_for_thinking(self, monkeypatch):
        monkeypatch.delenv("MAX_OUTPUT_TOKENS_SUMMARY_FEEDBACK", raising=False)
        monkeypatch.setenv("APP_ENV", "test")
        fresh_settings = Settings()
        assert fresh_settings.MAX_OUTPUT_TOKENS_SUMMARY_FEEDBACK >= 16384

    async def test_retries_once_when_truncated_by_max_tokens(self):
        truncated_response = SimpleNamespace(
            text='{\n  "lesson_summary": "Partial text... honest note that \'I\'',
            candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],
            usage_metadata=SimpleNamespace(
                prompt_token_count=900,
                candidates_token_count=548,
                thoughts_token_count=1500,
            ),
        )
        complete_response = SimpleNamespace(
            text=_VALID_SUMMARY_JSON,
            candidates=[SimpleNamespace(finish_reason=types.FinishReason.STOP)],
            usage_metadata=SimpleNamespace(
                prompt_token_count=900,
                candidates_token_count=420,
                thoughts_token_count=300,
            ),
        )
        client = MagicMock(spec=genai.Client)
        client.aio = MagicMock()
        client.aio.models = MagicMock()
        client.aio.models.generate_content = AsyncMock(side_effect=[truncated_response, complete_response])

        result = await generate_summary_from_prompt(
            SummaryGenerationParams(
                prompt="Evaluate the lesson.",
                model_name="gemini-helium",
                thinking_level=ThinkingLevel.MEDIUM,
                run_id="run-truncated",
            ),
            client=client,
        )

        assert isinstance(result, SummaryFeedbackResponse)
        assert result.lesson_summary == "Teacher facilitated a discussion on linear systems."
        assert client.aio.models.generate_content.await_count == 2
        first_cfg = client.aio.models.generate_content.call_args_list[0].kwargs["config"]
        retry_cfg = client.aio.models.generate_content.call_args_list[1].kwargs["config"]
        assert first_cfg.thinking_config.thinking_level == types.ThinkingLevel.MEDIUM
        assert retry_cfg.thinking_config.thinking_level == types.ThinkingLevel.LOW
        assert retry_cfg.max_output_tokens > first_cfg.max_output_tokens

    async def test_max_tokens_retry_preserves_minimal_thinking_and_logs_diagnostics_on_second_failure(self):
        truncated_response = SimpleNamespace(
            text='{\n  "lesson_summary": "Still cut off',
            candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS)],
            usage_metadata=SimpleNamespace(
                prompt_token_count=500,
                candidates_token_count=1000,
                thoughts_token_count=200,
            ),
        )
        client = MagicMock(spec=genai.Client)
        client.aio = MagicMock()
        client.aio.models = MagicMock()
        client.aio.models.generate_content = AsyncMock(side_effect=[truncated_response, truncated_response])

        with patch("app.core.adk.summary_feedback.logger") as mock_logger:
            result = await generate_summary_from_prompt(
                SummaryGenerationParams(
                    prompt="Evaluate the lesson.",
                    model_name="gemini-helium",
                    thinking_level=ThinkingLevel.MINIMAL,
                    run_id="run-double-truncated",
                ),
                client=client,
            )

        assert result == SUMMARY_GENERATION_FAILED_MESSAGE
        assert client.aio.models.generate_content.await_count == 2
        retry_cfg = client.aio.models.generate_content.call_args_list[1].kwargs["config"]
        assert retry_cfg.thinking_config.thinking_level == types.ThinkingLevel.MINIMAL
        failure_calls = [
            call for call in mock_logger.warning.call_args_list if call.args == ("summary_feedback_generation_failed",)
        ]
        assert len(failure_calls) == 1
        assert failure_calls[0].kwargs["finish_reason"] == str(types.FinishReason.MAX_TOKENS)
        assert failure_calls[0].kwargs["thoughts_tokens"] == 200
        assert failure_calls[0].kwargs["completion_tokens"] == 1000
        assert failure_calls[0].kwargs["model"] == "gemini-helium"
