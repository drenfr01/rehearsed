"""Shared summary feedback generation service backed by ``google.genai``.

Callers load database inputs in a short-lived UnitOfWork and close it before
calling ``generate_summary_feedback`` so no connection is held during LLM I/O.
"""

from typing import Any

from google import genai
from sqlalchemy.exc import SQLAlchemyError

from app.core.adk.snapshot import _map_agent_configs
from app.core.adk.summary_feedback import (
    NO_SUMMARY_CONFIG_MESSAGE,
    SUMMARY_GENERATION_FAILED_MESSAGE,
    SummaryGenerationParams,
    generate_summary_from_prompt,
)
from app.core.adk.types import resolve_agent_config
from app.core.config import settings
from app.core.logging import logger
from app.core.prompts.feedback import format_feedback_instructions
from app.models.agent_llm_config import AgentType, ThinkingLevel
from app.models.feedback import Feedback, FeedbackType
from app.schemas.feedback import SummaryFeedbackResponse
from app.services.database.uow import UnitOfWork

__all__ = [
    "NO_SUMMARY_CONFIG_MESSAGE",
    "SUMMARY_GENERATION_FAILED_MESSAGE",
    "generate_summary_feedback",
    "load_summary_feedback_inputs",
]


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


async def load_summary_feedback_inputs(
    uow: UnitOfWork,
    scenario_id: int,
) -> tuple[Feedback | None, str, ThinkingLevel]:
    """Load summary feedback config, model name, and thinking level in one UnitOfWork."""
    feedback = await uow.feedback.get_feedback_by_type(FeedbackType.SUMMARY, scenario_id)
    try:
        raw_configs = await uow.agent_llm_config.get_config_snapshot()
        role_cfg = resolve_agent_config(_map_agent_configs(raw_configs), AgentType.SUMMARY_FEEDBACK)
        return feedback, role_cfg.model_name, role_cfg.thinking_level
    except (SQLAlchemyError, KeyError, ValueError) as exc:
        logger.warning("summary_feedback_model_resolution_failed", error=str(exc))
        return feedback, settings.LLM_MODEL, ThinkingLevel.MEDIUM


async def generate_summary_feedback(
    feedback: Feedback | None,
    conversation_messages: list[dict[str, Any]],
    *,
    model_name: str | None = None,
    thinking_level: ThinkingLevel = ThinkingLevel.MEDIUM,
    client: genai.Client | None = None,
) -> SummaryFeedbackResponse | str:
    """Generate structured summary feedback from loaded config without holding a DB session."""
    if feedback is None:
        logger.warning("summary_feedback_not_found")
        return NO_SUMMARY_CONFIG_MESSAGE

    system_instructions = format_feedback_instructions(
        objective=feedback.objective,
        instructions=feedback.instructions,
        constraints=feedback.constraints,
        context=feedback.context,
        output_format=feedback.output_format,
    ).strip()
    prompt = f"{system_instructions}\n\nConversation transcript:\n{_format_transcript(conversation_messages)}"
    return await generate_summary_from_prompt(
        SummaryGenerationParams(
            prompt=prompt,
            model_name=model_name or settings.LLM_MODEL,
            thinking_level=thinking_level,
            run_id="gemini-live",
        ),
        client=client,
    )
