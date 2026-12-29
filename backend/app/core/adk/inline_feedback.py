"""Disconnect-safe inline coaching feedback generation persisted to ``public.inline_feedback``."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import httpx
from google import genai
from google.auth.exceptions import GoogleAuthError
from google.genai import types
from google.genai.errors import APIError
from langfuse import observe
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.adk.models import build_thinking_config, parse_structured_json
from app.core.adk.prompts import build_inline_feedback_prompt
from app.core.adk.types import HistorySummary, InlineFeedbackConfig
from app.core.config import settings
from app.core.logging import logger
from app.models.agent_llm_config import ThinkingLevel
from app.models.simulation import InlineFeedbackStatus
from app.services.database.base import DatabaseService

_RECOVERABLE_ERRORS = (
    APIError,
    ValidationError,
    json.JSONDecodeError,
    ValueError,
    RuntimeError,
    SQLAlchemyError,
    httpx.HTTPError,
    TimeoutError,
    OSError,
    GoogleAuthError,
)


class InlineFeedbackPayload(BaseModel):
    """Structured JSON schema returned by the inline coaching feedback model."""

    feedback_items: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class InlineFeedbackRequest:
    """Bundled inputs required to generate and persist one turn's inline feedback."""

    session_id: str
    turn_id: str
    model_name: str
    thinking_level: ThinkingLevel | str
    config: InlineFeedbackConfig
    teacher_text: str
    student_name: str
    student_reply: str
    recent_history: Sequence[HistorySummary] = ()
    student_names: Mapping[str, str] = field(default_factory=dict)


def _parse_feedback_items(raw_text: str | None) -> list[str]:
    """Parse structured JSON feedback items, tolerating markdown fences."""
    if not raw_text:
        return []
    parsed = parse_structured_json(raw_text, InlineFeedbackPayload)
    return [item.strip() for item in parsed.feedback_items if item.strip()]


async def _persist_feedback(
    database_service: DatabaseService,
    session_id: str,
    turn_id: str,
    items: list[str],
    status: InlineFeedbackStatus,
) -> None:
    """Persist inline feedback in a short, isolated Unit of Work transaction."""
    async with database_service.unit_of_work() as uow:
        await uow.simulation_sessions.upsert_inline_feedback(
            session_id=session_id,
            turn_id=turn_id,
            feedback_items=items,
            status=status,
        )


def _build_gen_config(thinking_level: ThinkingLevel | str) -> types.GenerateContentConfig:
    """Build Gemini structured-output generation config for inline coaching feedback."""
    return types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=InlineFeedbackPayload,
        max_output_tokens=settings.MAX_OUTPUT_TOKENS_INLINE_FEEDBACK,
        temperature=settings.DEFAULT_LLM_TEMPERATURE,
        thinking_config=build_thinking_config(thinking_level, include_thoughts=False),
    )


@observe(name="adk_inline_feedback", as_type="generation", capture_input=False)
async def generate_and_persist_inline_feedback(
    request: InlineFeedbackRequest,
    *,
    client: genai.Client,
    database_service: DatabaseService,
) -> list[str] | None:
    """Generate inline feedback outside ``adk.sessions`` and persist to ``public.inline_feedback``."""
    prompt = build_inline_feedback_prompt(
        config=request.config,
        teacher_text=request.teacher_text,
        student_name=request.student_name,
        student_reply=request.student_reply,
        recent_history=request.recent_history,
        student_names=request.student_names,
    )
    try:
        response = await client.aio.models.generate_content(
            model=request.model_name,
            contents=prompt,
            config=_build_gen_config(request.thinking_level),
        )
        items = _parse_feedback_items(getattr(response, "text", None))
        await _persist_feedback(
            database_service,
            request.session_id,
            request.turn_id,
            items,
            InlineFeedbackStatus.READY,
        )
        return items
    except _RECOVERABLE_ERRORS as exc:
        logger.warning(
            "inline_feedback_generation_failed",
            session_id=request.session_id,
            turn_id=request.turn_id,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        await _mark_feedback_failed(database_service, request.session_id, request.turn_id)
        return None


async def _mark_feedback_failed(
    database_service: DatabaseService,
    session_id: str,
    turn_id: str,
) -> None:
    """Best-effort persistence of ``InlineFeedbackStatus.FAILED`` without crashing callers."""
    try:
        await _persist_feedback(database_service, session_id, turn_id, [], InlineFeedbackStatus.FAILED)
    except SQLAlchemyError as db_exc:
        logger.error(
            "inline_feedback_status_persist_failed",
            session_id=session_id,
            turn_id=turn_id,
            error=str(db_exc),
        )
