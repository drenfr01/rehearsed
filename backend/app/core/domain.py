"""Framework-free domain and SSE streaming event data structures."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class TurnStreamEventType(StrEnum):
    """Event types emitted over SSE on ``POST /api/v1/sessions/{run_id}/turn``."""

    UTTERANCE_TRANSCRIBED = "utterance_transcribed"
    GUARDRAIL_BLOCKED = "guardrail_blocked"
    STUDENT_TEXT_DELTA = "student_text_delta"
    STUDENT_RESPONSE = "student_response"
    WHITEBOARD_UPDATE = "whiteboard_update"
    WHITEBOARD_CONFLICT = "whiteboard_conflict"
    STUDENT_AUDIO_CHUNK = "student_audio_chunk"
    STUDENT_AUDIO = "student_audio"
    INLINE_FEEDBACK = "inline_feedback"
    WARNING = "warning"
    ERROR = "error"
    DONE = "done"


@dataclass(frozen=True, slots=True)
class WhiteboardContext:
    """Whiteboard state and optional snapshot attached to a single classroom turn."""

    image_bytes: bytes | None = None
    image_mime_type: str = "image/webp"
    snapshot_key: str | None = None
    base_version: int = 0
    board_diff: list[dict[str, Any]] = field(default_factory=list)
    freehand_strokes: list[dict[str, Any]] = field(default_factory=list)
    freehand_changed: bool = False
    focused_element_id: str | None = None
    narrated_board: str = ""
    current_elements: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class TurnRequest:
    """Bundled turn inputs passed across orchestrator layers (satisfies PLR0913)."""

    run_id: str
    user_id: int
    scenario_id: int
    turn_id: str
    teacher_text: str | None = None
    teacher_audio: bytes | None = None
    teacher_audio_mime_type: str = "audio/webm"
    target_agent_id: str | None = None
    whiteboard: WhiteboardContext | None = None


@dataclass(frozen=True, slots=True)
class TurnStreamEvent:
    """Typed event emitted over SSE on ``POST /api/v1/sessions/{run_id}/turn``."""

    type: TurnStreamEventType
    turn_id: str
    payload: dict[str, Any] = field(default_factory=dict)
