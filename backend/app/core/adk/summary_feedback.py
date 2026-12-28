"""ADK-backed unified summary feedback generation reading DB thinking_level config."""

import json
from dataclasses import dataclass
from typing import Any

from google import genai
from google.genai import types
from google.genai.errors import APIError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.adk.models import build_thinking_config, build_vertex_client
from app.core.config import settings
from app.core.logging import logger
from app.core.prompts.feedback import format_feedback_instructions
from app.models.agent_llm_config import AgentType, ThinkingLevel
from app.models.feedback import FeedbackType
from app.schemas.graph import SummaryFeedbackResponse
from app.services.database.base import DatabaseService

NO_SUMMARY_CONFIG_MESSAGE = "No summary feedback configured for this scenario."
SUMMARY_GENERATION_FAILED_MESSAGE = "Could not generate summary feedback"


@dataclass(frozen=True, slots=True)
class SessionSummaryRequest:
    """Bundled server-side inputs for generating a run's summary feedback."""

    run_id: str
    scenario_id: int
    messages: list[dict[str, Any]]
    inline_feedback: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class _SummaryPromptConfig:
    """Resolved summary feedback prompt and model configuration."""

    system_instructions: str
    model_name: str
    thinking_level: ThinkingLevel


async def _load_summary_prompt_config(
    database_service: DatabaseService,
    scenario_id: int,
) -> _SummaryPromptConfig | None:
    """Load summary feedback prompt, model name, and thinking level in one short Tx."""
    async with database_service.unit_of_work() as uow:
        feedback = await uow.feedback.get_feedback_by_type(FeedbackType.SUMMARY, scenario_id)
        if feedback is None:
            return None
        all_configs = await uow.agent_llm_config.get_all_configs_with_models()

    role_cfg = all_configs.get(AgentType.SUMMARY_FEEDBACK.value)
    model_name = role_cfg["model_name"] if role_cfg else settings.LLM_MODEL
    thinking_level = ThinkingLevel(role_cfg["thinking_level"]) if role_cfg else ThinkingLevel.MEDIUM
    system_instructions = format_feedback_instructions(
        objective=feedback.objective,
        instructions=feedback.instructions,
        constraints=feedback.constraints,
        context=feedback.context,
        output_format=feedback.output_format,
    ).strip()
    return _SummaryPromptConfig(
        system_instructions=system_instructions,
        model_name=model_name,
        thinking_level=thinking_level,
    )


def _format_transcript(messages: list[dict[str, Any]], inline_feedback: list[dict[str, Any]]) -> str:
    """Render ADK conversation messages and persisted inline feedback into a single prompt."""
    transcript_lines: list[str] = []
    for msg in messages:
        text = str(msg.get("text", "")).strip()
        if not text:
            continue
        speaker = "Teacher" if msg.get("author") == "user" else str(msg.get("author", "Student"))
        transcript_lines.append(f"{speaker}: {text}")

    feedback_lines: list[str] = []
    for record in inline_feedback:
        items = record.get("items") or []
        if not items:
            continue
        turn_id = record.get("turn_id", "")
        joined = "; ".join(str(item) for item in items)
        feedback_lines.append(f"- Turn {turn_id}: {joined}")

    sections = [
        "Conversation transcript:",
        "\n".join(transcript_lines) if transcript_lines else "(no messages recorded)",
    ]
    if feedback_lines:
        sections.extend(["", "Inline coaching notes recorded during the lesson:", *feedback_lines])
    return "\n".join(sections)


def _parse_summary_response(raw_text: str | None) -> SummaryFeedbackResponse:
    """Parse structured JSON summary feedback, tolerating markdown code fences."""
    if not raw_text:
        raise ValueError("Empty summary feedback response")
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").removeprefix("json").strip()
    return SummaryFeedbackResponse.model_validate(json.loads(cleaned))


async def generate_adk_summary_feedback(
    request: SessionSummaryRequest,
    *,
    database_service: DatabaseService,
    client: genai.Client | None = None,
) -> SummaryFeedbackResponse | str:
    """Generate structured summary feedback from server-side ADK events and inline notes."""
    try:
        config = await _load_summary_prompt_config(database_service, request.scenario_id)
    except SQLAlchemyError as exc:
        logger.warning("adk_summary_config_load_failed", run_id=request.run_id, error=str(exc))
        return SUMMARY_GENERATION_FAILED_MESSAGE

    if config is None:
        logger.warning("summary_feedback_not_found", scenario_id=request.scenario_id, run_id=request.run_id)
        return NO_SUMMARY_CONFIG_MESSAGE

    prompt = f"{config.system_instructions}\n\n{_format_transcript(request.messages, request.inline_feedback)}"
    gen_config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=SummaryFeedbackResponse,
        max_output_tokens=settings.MAX_OUTPUT_TOKENS_SUMMARY_FEEDBACK,
        temperature=settings.DEFAULT_LLM_TEMPERATURE,
        thinking_config=build_thinking_config(config.thinking_level, include_thoughts=False),
    )
    active_client = client if client is not None else build_vertex_client()
    try:
        response = await active_client.aio.models.generate_content(
            model=config.model_name,
            contents=prompt,
            config=gen_config,
        )
        return _parse_summary_response(getattr(response, "text", None))
    except (APIError, ValidationError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
        logger.warning(
            "adk_summary_feedback_generation_failed",
            run_id=request.run_id,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return SUMMARY_GENERATION_FAILED_MESSAGE
