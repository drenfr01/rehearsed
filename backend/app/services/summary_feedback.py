"""Shared summary feedback generation service backed by ``google.genai``."""

import json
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
from app.services.database import UnitOfWork, database_service

NO_SUMMARY_CONFIG_MESSAGE = "No summary feedback configured for this scenario."
SUMMARY_GENERATION_FAILED_MESSAGE = "Could not generate summary feedback"


async def _load_summary_feedback_config(scenario_id: int, uow: UnitOfWork | None):
    """Fetch summary feedback configuration using ``uow`` or a short-lived UnitOfWork."""
    if uow is not None:
        return await uow.feedback.get_feedback_by_type(FeedbackType.SUMMARY, scenario_id)
    async with database_service.unit_of_work() as db_uow:
        return await db_uow.feedback.get_feedback_by_type(FeedbackType.SUMMARY, scenario_id)


async def _resolve_summary_model_and_thinking(uow: UnitOfWork | None) -> tuple[str, ThinkingLevel]:
    """Resolve DB-configured model name and thinking level for ``summary_feedback``."""
    try:
        if uow is not None:
            configs = await uow.agent_llm_config.get_all_configs_with_models()
        else:
            async with database_service.unit_of_work() as db_uow:
                configs = await db_uow.agent_llm_config.get_all_configs_with_models()
        role_cfg = configs.get(AgentType.SUMMARY_FEEDBACK.value)
        if role_cfg is not None:
            return role_cfg["model_name"], ThinkingLevel(role_cfg["thinking_level"])
    except (SQLAlchemyError, KeyError, ValueError) as exc:
        logger.warning("summary_feedback_model_resolution_failed", error=str(exc))
    return settings.LLM_MODEL, ThinkingLevel.MEDIUM


def _format_transcript(conversation_messages: list[dict[str, Any]]) -> str:
    """Format conversation transcript dicts into a compact prompt section."""
    lines: list[str] = []
    for msg in conversation_messages:
        text = str(msg.get("text", "")).strip()
        if not text:
            continue
        speaker = "Teacher" if msg.get("role") == "user" else "Student"
        lines.append(f"{speaker}: {text}")
    return "\n".join(lines) if lines else "(no messages recorded)"


def _parse_summary_payload(raw_text: str | None) -> SummaryFeedbackResponse:
    """Parse structured JSON summary feedback, tolerating optional markdown fences."""
    if not raw_text:
        raise ValueError("Empty summary feedback response")
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").removeprefix("json").strip()
    return SummaryFeedbackResponse.model_validate(json.loads(cleaned))


async def generate_summary_feedback(
    scenario_id: int,
    conversation_messages: list[dict[str, Any]],
    *,
    uow: UnitOfWork | None = None,
    client: genai.Client | None = None,
) -> SummaryFeedbackResponse | str:
    """Generate structured summary feedback for a conversation via async Gemini."""
    feedback = await _load_summary_feedback_config(scenario_id, uow)
    if feedback is None:
        logger.warning("summary_feedback_not_found", scenario_id=scenario_id)
        return NO_SUMMARY_CONFIG_MESSAGE

    system_instructions = format_feedback_instructions(
        objective=feedback.objective,
        instructions=feedback.instructions,
        constraints=feedback.constraints,
        context=feedback.context,
        output_format=feedback.output_format,
    ).strip()
    prompt = f"{system_instructions}\n\nConversation transcript:\n{_format_transcript(conversation_messages)}"
    model_name, thinking_level = await _resolve_summary_model_and_thinking(uow)
    gen_config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=SummaryFeedbackResponse,
        max_output_tokens=settings.MAX_OUTPUT_TOKENS_SUMMARY_FEEDBACK,
        temperature=settings.DEFAULT_LLM_TEMPERATURE,
        thinking_config=build_thinking_config(thinking_level, include_thoughts=False),
    )
    active_client = client if client is not None else build_vertex_client()
    try:
        response = await active_client.aio.models.generate_content(
            model=model_name,
            contents=prompt,
            config=gen_config,
        )
        return _parse_summary_payload(getattr(response, "text", None))
    except (APIError, ValidationError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
        logger.warning("summary_feedback_generation_failed", error_type=type(exc).__name__, error=str(exc))
        return SUMMARY_GENERATION_FAILED_MESSAGE
