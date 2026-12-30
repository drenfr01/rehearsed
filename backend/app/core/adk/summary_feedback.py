"""ADK-backed unified summary feedback generation reading DB thinking_level config."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from google import genai
from google.genai import types
from google.genai.errors import APIError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.adk.models import build_thinking_config, build_vertex_client, parse_structured_json
from app.core.adk.prompts import format_conversation_history
from app.core.adk.snapshot import _map_agent_configs
from app.core.adk.telemetry import adk_trace_context
from app.core.adk.types import (
    HistorySummary,
    InlineFeedbackEntry,
    SessionMessageEntry,
    resolve_agent_config,
)
from app.core.config import compute_research_subject_id, settings
from app.core.logging import logger
from app.core.prompts.feedback import format_feedback_instructions
from app.models.agent_llm_config import AgentType, ThinkingLevel
from app.models.feedback import FeedbackType
from app.schemas.feedback import SummaryFeedbackResponse
from app.services.database.base import DatabaseService

NO_SUMMARY_CONFIG_MESSAGE = "No summary feedback configured for this scenario."
SUMMARY_GENERATION_FAILED_MESSAGE = "Could not generate summary feedback"
_TRUNCATION_RETRY_MIN_TOKENS = 16384
_STEP_DOWN_THINKING_LEVELS = frozenset({ThinkingLevel.MEDIUM, ThinkingLevel.HIGH, ThinkingLevel.XHIGH})


@dataclass(frozen=True, slots=True)
class SessionSummaryRequest:
    """Bundled server-side inputs for generating a run's summary feedback."""

    run_id: str
    scenario_id: int | None
    messages: Sequence[SessionMessageEntry | dict[str, Any]]
    inline_feedback: Sequence[InlineFeedbackEntry | dict[str, Any]]
    scenario_snapshot: dict[str, Any] | None = None
    research_subject_id: str = ""
    student_names: dict[str, str] | None = None


@dataclass(frozen=True, slots=True)
class _SummaryPromptConfig:
    """Resolved summary feedback prompt and model configuration."""

    system_instructions: str
    model_name: str
    thinking_level: ThinkingLevel


def _instructions_from_dict(data: dict[str, Any]) -> str:
    """Format summary feedback instructions from a snapshot dictionary."""
    return format_feedback_instructions(
        objective=str(data.get("objective", "")),
        instructions=str(data.get("instructions", "")),
        constraints=str(data.get("constraints", "")),
        context=str(data.get("context", "")),
        output_format=str(data.get("output_format") or ""),
    ).strip()


def _snapshot_summary_dict(snapshot: dict[str, Any] | None) -> dict[str, Any] | None:
    """Extract frozen ``feedback.summary`` dict from a run snapshot when present."""
    if not isinstance(snapshot, dict):
        return None
    feedback = snapshot.get("feedback")
    if not isinstance(feedback, dict):
        return None
    summary = feedback.get("summary")
    return summary if isinstance(summary, dict) else None


async def _load_summary_prompt_config(
    database_service: DatabaseService,
    request: SessionSummaryRequest,
) -> _SummaryPromptConfig | None:
    """Load summary feedback prompt, model name, and thinking level in one short read Tx."""
    frozen = _snapshot_summary_dict(request.scenario_snapshot)
    async with database_service.unit_of_work() as uow:
        raw_configs = await uow.agent_llm_config.get_config_snapshot()
        feedback_row = (
            None
            if frozen is not None or request.scenario_id is None
            else await uow.feedback.get_feedback_by_type(FeedbackType.SUMMARY, request.scenario_id)
        )

    if frozen is not None:
        instructions = _instructions_from_dict(frozen)
    elif feedback_row is not None:
        instructions = format_feedback_instructions(
            objective=feedback_row.objective,
            instructions=feedback_row.instructions,
            constraints=feedback_row.constraints,
            context=feedback_row.context,
            output_format=feedback_row.output_format,
        ).strip()
    else:
        return None

    role_cfg = resolve_agent_config(_map_agent_configs(raw_configs), AgentType.SUMMARY_FEEDBACK)
    return _SummaryPromptConfig(
        system_instructions=instructions,
        model_name=role_cfg.model_name,
        thinking_level=role_cfg.thinking_level,
    )


def _resolve_message_speaker(author: str, metadata: dict[str, Any] | None) -> str:
    """Resolve display speaker from ADK message author and ``custom_metadata``."""
    if author == "user":
        return "user"
    meta = metadata or {}
    return str(meta.get("student_name") or meta.get("selected_student_id") or author)


def _normalize_messages(messages: Sequence[SessionMessageEntry | dict[str, Any]]) -> list[HistorySummary]:
    """Convert typed or dict message entries into ``HistorySummary`` items."""
    items: list[HistorySummary] = []
    for msg in messages:
        if isinstance(msg, SessionMessageEntry):
            author, text, metadata = msg.author, msg.text.strip(), msg.metadata
        else:
            author = str(msg.get("author", "Student"))
            text = str(msg.get("text", "")).strip()
            raw_meta = msg.get("metadata")
            metadata = raw_meta if isinstance(raw_meta, dict) else {}
        if text:
            items.append(HistorySummary(speaker=_resolve_message_speaker(author, metadata), text=text))
    return items


def _normalize_feedback_lines(inline_feedback: Sequence[InlineFeedbackEntry | dict[str, Any]]) -> list[str]:
    """Format inline feedback entries into compact coaching note lines."""
    lines: list[str] = []
    for record in inline_feedback:
        if isinstance(record, InlineFeedbackEntry):
            turn_id, items = record.turn_id, record.items
        else:
            turn_id, items = str(record.get("turn_id", "")), list(record.get("items") or [])
        if items:
            lines.append(f"- Turn {turn_id}: {'; '.join(str(item) for item in items)}")
    return lines


def _format_transcript(request: SessionSummaryRequest) -> str:
    """Render ADK conversation messages and persisted inline feedback into a single prompt."""
    transcript_block = format_conversation_history(
        _normalize_messages(request.messages),
        student_names=request.student_names,
        empty_label="(no messages recorded)",
    )
    sections = ["Conversation transcript:", transcript_block]
    feedback_lines = _normalize_feedback_lines(request.inline_feedback)
    if feedback_lines:
        sections.extend(["", "Inline coaching notes recorded during the lesson:", *feedback_lines])
    return "\n".join(sections)


@dataclass(frozen=True, slots=True)
class SummaryGenerationParams:
    """Prompt, model, and trace metadata for a single Gemini summary-feedback call."""

    prompt: str
    model_name: str
    thinking_level: ThinkingLevel
    run_id: str
    research_subject_id: str = ""
    trace_name: str = "summary_feedback"


def _build_summary_config(
    thinking_level: ThinkingLevel,
    *,
    max_output_tokens: int | None = None,
) -> types.GenerateContentConfig:
    """Build Gemini structured-output generation config for summary feedback."""
    resolved_tokens = (
        max_output_tokens if max_output_tokens is not None else settings.MAX_OUTPUT_TOKENS_SUMMARY_FEEDBACK
    )
    return types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=SummaryFeedbackResponse,
        max_output_tokens=resolved_tokens,
        temperature=settings.DEFAULT_LLM_TEMPERATURE,
        thinking_config=build_thinking_config(thinking_level, include_thoughts=False),
    )


def _first_finish_reason(response: Any) -> Any:
    """Return the first candidate's ``finish_reason`` when present on a Gemini response."""
    candidates = getattr(response, "candidates", None)
    if not candidates:
        return None
    return getattr(candidates[0], "finish_reason", None)


def _is_max_tokens_truncation(response: Any) -> bool:
    """Return True when Gemini stopped generating because ``max_output_tokens`` was reached."""
    reason = _first_finish_reason(response)
    return reason == types.FinishReason.MAX_TOKENS or str(reason) == "MAX_TOKENS"


def _extract_response_diagnostics(response: Any) -> dict[str, Any]:
    """Extract finish reason and token usage counters for structured warning logs."""
    if response is None:
        return {}
    reason = _first_finish_reason(response)
    usage = getattr(response, "usage_metadata", None)
    return {
        "finish_reason": str(reason) if reason is not None else None,
        "prompt_tokens": getattr(usage, "prompt_token_count", None),
        "completion_tokens": getattr(usage, "candidates_token_count", None),
        "thoughts_tokens": getattr(usage, "thoughts_token_count", None),
    }


def _retry_thinking_level(level: ThinkingLevel) -> ThinkingLevel:
    """Step down high thinking effort to ``LOW`` on a truncation retry while preserving ``MINIMAL``/``LOW``."""
    return ThinkingLevel.LOW if level in _STEP_DOWN_THINKING_LEVELS else level


async def _call_summary_model(
    client: genai.Client,
    params: SummaryGenerationParams,
    *,
    thinking_level: ThinkingLevel,
    max_output_tokens: int,
) -> Any:
    """Invoke ``generate_content`` once with the given thinking level and output token budget."""
    return await client.aio.models.generate_content(
        model=params.model_name,
        contents=params.prompt,
        config=_build_summary_config(thinking_level, max_output_tokens=max_output_tokens),
    )


async def _generate_with_truncation_retry(
    client: genai.Client,
    params: SummaryGenerationParams,
) -> tuple[Any, ThinkingLevel, int]:
    """Call Gemini for summary feedback and retry once if truncated by ``MAX_TOKENS``."""
    thinking = params.thinking_level
    max_tokens = settings.MAX_OUTPUT_TOKENS_SUMMARY_FEEDBACK
    response = await _call_summary_model(client, params, thinking_level=thinking, max_output_tokens=max_tokens)
    if not _is_max_tokens_truncation(response):
        return response, thinking, max_tokens
    retry_thinking = _retry_thinking_level(thinking)
    retry_tokens = max(max_tokens * 2, _TRUNCATION_RETRY_MIN_TOKENS)
    logger.warning(
        "summary_feedback_truncated_retrying",
        run_id=params.run_id,
        model=params.model_name,
        thinking_level=thinking.value,
        retry_thinking_level=retry_thinking.value,
        max_output_tokens=max_tokens,
        retry_max_output_tokens=retry_tokens,
        **_extract_response_diagnostics(response),
    )
    retry_response = await _call_summary_model(
        client, params, thinking_level=retry_thinking, max_output_tokens=retry_tokens
    )
    return retry_response, retry_thinking, retry_tokens


async def generate_summary_from_prompt(
    params: SummaryGenerationParams,
    *,
    client: genai.Client | None = None,
) -> SummaryFeedbackResponse | str:
    """Invoke async Gemini structured output to produce summary feedback."""
    active_client = client if client is not None else build_vertex_client()
    subject_id = params.research_subject_id or compute_research_subject_id(0)
    active_thinking = params.thinking_level
    active_max_tokens = settings.MAX_OUTPUT_TOKENS_SUMMARY_FEEDBACK
    response: Any = None
    try:
        with adk_trace_context(
            run_id=params.run_id,
            research_subject_id=subject_id,
            trace_name=params.trace_name,
        ):
            response, active_thinking, active_max_tokens = await _generate_with_truncation_retry(active_client, params)
        return parse_structured_json(getattr(response, "text", None), SummaryFeedbackResponse)
    except (APIError, ValidationError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
        logger.warning(
            "summary_feedback_generation_failed",
            run_id=params.run_id,
            model=params.model_name,
            thinking_level=active_thinking.value,
            max_output_tokens=active_max_tokens,
            error_type=type(exc).__name__,
            error=str(exc),
            **_extract_response_diagnostics(response),
        )
        return SUMMARY_GENERATION_FAILED_MESSAGE


async def generate_adk_summary_feedback(
    request: SessionSummaryRequest,
    *,
    database_service: DatabaseService,
    client: genai.Client | None = None,
) -> SummaryFeedbackResponse | str:
    """Generate structured summary feedback from server-side ADK events and inline notes."""
    try:
        config = await _load_summary_prompt_config(database_service, request)
    except SQLAlchemyError as exc:
        logger.warning("adk_summary_config_load_failed", run_id=request.run_id, error=str(exc))
        return SUMMARY_GENERATION_FAILED_MESSAGE

    if config is None:
        logger.warning("summary_feedback_not_found", scenario_id=request.scenario_id, run_id=request.run_id)
        return NO_SUMMARY_CONFIG_MESSAGE

    prompt = f"{config.system_instructions}\n\n{_format_transcript(request)}"
    return await generate_summary_from_prompt(
        SummaryGenerationParams(
            prompt=prompt,
            model_name=config.model_name,
            thinking_level=config.thinking_level,
            run_id=request.run_id,
            research_subject_id=request.research_subject_id,
        ),
        client=client,
    )
