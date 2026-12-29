"""Single-call multimodal Gemini audio ingress combining transcription and student routing."""

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass

from google import genai
from google.genai import types
from pydantic import BaseModel, Field, ValidationError

from app.core.adk.models import build_thinking_config, build_vertex_client, parse_structured_json
from app.core.adk.routing import format_routing_context
from app.core.adk.types import HistorySummary, StudentProfile
from app.core.config import settings
from app.core.logging import logger
from app.models.agent_llm_config import ThinkingLevel

ALLOWED_AUDIO_MIME_TYPES: frozenset[str] = frozenset(
    {
        "audio/webm",
        "audio/ogg",
        "audio/wav",
        "audio/mp4",
        "audio/mpeg",
        "audio/flac",
        "audio/aac",
    }
)


def normalize_audio_mime_type(raw_mime_type: str | None) -> str:
    """Strip codec parameters (e.g. ``;codecs=opus``) and validate against the audio allowlist."""
    base = (raw_mime_type or "audio/webm").split(";", 1)[0].strip().lower()
    if base not in ALLOWED_AUDIO_MIME_TYPES:
        raise ValueError(f"Unsupported audio MIME type '{base}'. Allowed: {sorted(ALLOWED_AUDIO_MIME_TYPES)}")
    return base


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
    explicit_target_student_id: str | None = None


@dataclass(frozen=True, slots=True)
class VoiceIngressOutput:
    """Validated transcript, optional student route, and measured latency."""

    utterance_text: str
    target_student_id: str | None
    stt_ms: float


def _build_voice_ingress_prompt(
    students: Sequence[StudentProfile],
    recent_history: Sequence[HistorySummary],
    *,
    explicit_target_student_id: str | None = None,
) -> str:
    """Build the multimodal prompt requesting verbatim transcription and optional routing."""
    routing_instruction = (
        f"2. The teacher already selected student '{explicit_target_student_id}'; echo that ID or null."
        if explicit_target_student_id
        else "2. Set target_student_id to the single best student ID from the roster below, or null if unsure."
    )
    sections = [
        "Listen to the teacher's audio clip and return JSON matching the schema.",
        "1. Set utterance_text to the verbatim transcript of what the teacher said.",
        routing_instruction,
        "",
        *format_routing_context(students, recent_history),
    ]
    return "\n".join(sections)


def _build_response_schema(students: Sequence[StudentProfile]) -> types.Schema:
    """Build a constrained JSON schema restricting ``target_student_id`` to valid student IDs."""
    student_ids = [student.id for student in students]
    target_schema = (
        types.Schema(type=types.Type.STRING, enum=student_ids, nullable=True)
        if student_ids
        else types.Schema(type=types.Type.STRING, nullable=True)
    )
    return types.Schema(
        type=types.Type.OBJECT,
        properties={
            "utterance_text": types.Schema(type=types.Type.STRING),
            "target_student_id": target_schema,
        },
        required=["utterance_text"],
    )


def _resolve_target_student_id(raw_target: str | None, students: Sequence[StudentProfile]) -> str | None:
    """Match an exact student ID or fall back to case-insensitive display name match."""
    if not raw_target:
        return None
    cleaned = raw_target.strip()
    for student in students:
        if student.id == cleaned:
            return student.id
    lowered = cleaned.lower()
    matches = [student.id for student in students if student.name.strip().lower() == lowered]
    return matches[0] if len(matches) == 1 else None


def _parse_voice_ingress_result(raw_text: str | None, students: Sequence[StudentProfile]) -> VoiceIngressResult:
    """Parse structured ingress JSON safely and sanitize ``target_student_id``."""
    if not raw_text or not raw_text.strip():
        return VoiceIngressResult(utterance_text="", target_student_id=None)
    try:
        parsed = parse_structured_json(raw_text, VoiceIngressResult)
    except (ValidationError, json.JSONDecodeError, ValueError) as exc:
        logger.warning("adk_voice_ingress_parse_failed", error_type=type(exc).__name__, error=str(exc))
        return VoiceIngressResult(utterance_text="", target_student_id=None)
    return VoiceIngressResult(
        utterance_text=parsed.utterance_text.strip(),
        target_student_id=_resolve_target_student_id(parsed.target_student_id, students),
    )


async def transcribe_and_route_audio(
    request: VoiceIngressRequest,
    *,
    client: genai.Client,
) -> VoiceIngressOutput:
    """Transcribe teacher audio and optionally route to a student in one async Gemini call."""
    start = time.perf_counter()
    normalized_mime = normalize_audio_mime_type(request.mime_type)
    prompt = _build_voice_ingress_prompt(
        request.students,
        request.recent_history,
        explicit_target_student_id=request.explicit_target_student_id,
    )
    contents = [
        types.Part.from_bytes(data=request.audio_bytes, mime_type=normalized_mime),
        types.Part(text=prompt),
    ]
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=_build_response_schema(request.students),
        max_output_tokens=settings.MAX_OUTPUT_TOKENS_VOICE_INGRESS,
        temperature=0.0,
        thinking_config=build_thinking_config(request.thinking_level, include_thoughts=False),
    )
    response = await client.aio.models.generate_content(
        model=request.model_name,
        contents=contents,
        config=config,
    )
    parsed = _parse_voice_ingress_result(getattr(response, "text", None), request.students)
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


async def transcribe_audio_only(
    audio_bytes: bytes,
    *,
    mime_type: str = "audio/webm",
    client: genai.Client | None = None,
) -> str:
    """Transcribe an audio clip verbatim using Gemini (legacy ``/chatbot/chat`` shim)."""
    normalized_mime = normalize_audio_mime_type(mime_type)
    active_client = client if client is not None else build_vertex_client()
    contents = [
        types.Part.from_bytes(data=audio_bytes, mime_type=normalized_mime),
        types.Part(text="Return only the verbatim transcript of this teacher audio clip."),
    ]
    config = types.GenerateContentConfig(
        max_output_tokens=settings.MAX_OUTPUT_TOKENS_VOICE_INGRESS,
        temperature=0.0,
        thinking_config=build_thinking_config(ThinkingLevel.MINIMAL, include_thoughts=False),
    )
    response = await active_client.aio.models.generate_content(
        model=settings.LLM_MODEL,
        contents=contents,
        config=config,
    )
    return (getattr(response, "text", None) or "").strip()
