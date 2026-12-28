"""Single-call multimodal Gemini audio ingress combining transcription and student routing."""

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from app.core.adk.models import build_thinking_config
from app.core.adk.types import HistorySummary, StudentProfile
from app.core.config import settings
from app.core.logging import logger
from app.models.agent_llm_config import ThinkingLevel

_MAX_HISTORY_TURNS = 4
_MAX_SUMMARY_CHARS = 160


class VoiceIngressResult(BaseModel):
    """Structured output returned by the single-call Gemini voice ingress model."""

    utterance_text: str = Field(default="", description="Verbatim transcript of the teacher utterance")
    target_student_id: str | None = Field(
        default=None,
        description="Selected student ID from the allowed roster, or null if ambiguous",
    )


@dataclass(frozen=True, slots=True)
class VoiceIngressRequest:
    """Bundled inputs for a single-call audio transcription and routing turn."""

    audio_bytes: bytes
    mime_type: str
    model_name: str
    thinking_level: ThinkingLevel | str
    students: Sequence[StudentProfile]
    recent_history: Sequence[HistorySummary] = ()


@dataclass(frozen=True, slots=True)
class VoiceIngressOutput:
    """Validated transcript, optional student route, and measured latency."""

    utterance_text: str
    target_student_id: str | None
    stt_ms: float


def _summarize_line(text: str) -> str:
    """Collapse whitespace and truncate a line for compact audio-routing prompts."""
    compact = " ".join(text.split())
    if len(compact) <= _MAX_SUMMARY_CHARS:
        return compact
    return f"{compact[: _MAX_SUMMARY_CHARS - 3]}..."


def _build_voice_ingress_prompt(
    students: Sequence[StudentProfile],
    recent_history: Sequence[HistorySummary],
) -> str:
    """Build the multimodal prompt requesting verbatim transcription and optional routing."""
    roster_lines = [
        f"- {student.id} ({student.name}): {_summarize_line(student.objective or student.personality_description)}"
        for student in students
    ]
    history_tail = list(recent_history)[-_MAX_HISTORY_TURNS:]
    history_lines = [f"- {item.speaker}: {_summarize_line(item.text)}" for item in history_tail] or [
        "- (start of lesson)"
    ]
    sections = [
        "Listen to the teacher's audio clip and return JSON matching the schema.",
        "1. Set utterance_text to the verbatim transcript of what the teacher said.",
        "2. Set target_student_id to the single best student ID from the roster below, or null if unsure.",
        "",
        "Students:",
        *roster_lines,
        "",
        "Recent conversation:",
        *history_lines,
    ]
    return "\n".join(sections)


def _parse_voice_ingress_result(raw_text: str | None, valid_ids: set[str]) -> VoiceIngressResult:
    """Parse structured ingress JSON and sanitize ``target_student_id`` against ``valid_ids``."""
    if not raw_text:
        return VoiceIngressResult(utterance_text="", target_student_id=None)
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").removeprefix("json").strip()
    parsed = VoiceIngressResult.model_validate(json.loads(cleaned))
    target_id = parsed.target_student_id if parsed.target_student_id in valid_ids else None
    return VoiceIngressResult(utterance_text=parsed.utterance_text.strip(), target_student_id=target_id)


async def transcribe_and_route_audio(
    request: VoiceIngressRequest,
    *,
    client: genai.Client,
) -> VoiceIngressOutput:
    """Transcribe teacher audio and optionally route to a student in one async Gemini call."""
    start = time.perf_counter()
    prompt = _build_voice_ingress_prompt(request.students, request.recent_history)
    contents = [
        types.Part.from_bytes(data=request.audio_bytes, mime_type=request.mime_type or "audio/webm"),
        types.Part(text=prompt),
    ]
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=VoiceIngressResult,
        max_output_tokens=settings.MAX_OUTPUT_TOKENS_VOICE_INGRESS,
        temperature=0.0,
        thinking_config=build_thinking_config(request.thinking_level, include_thoughts=False),
    )
    response = await client.aio.models.generate_content(
        model=request.model_name,
        contents=contents,
        config=config,
    )
    valid_ids = {student.id for student in request.students}
    parsed = _parse_voice_ingress_result(getattr(response, "text", None), valid_ids)
    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
    logger.info(
        "adk_voice_ingress_completed",
        stt_ms=elapsed_ms,
        has_transcript=bool(parsed.utterance_text),
        target_student_id=parsed.target_student_id,
    )
    return VoiceIngressOutput(
        utterance_text=parsed.utterance_text,
        target_student_id=parsed.target_student_id,
        stt_ms=elapsed_ms,
    )
