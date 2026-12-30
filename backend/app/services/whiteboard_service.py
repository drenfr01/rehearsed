"""Transport-agnostic whiteboard validation, snapshot decoding, and commit orchestration."""

import base64
import binascii
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from app.core.whiteboard.engine import validate_actions_against_board
from app.core.whiteboard.narrator import narrate_board
from app.core.whiteboard.schemas import WhiteboardAction
from app.models.simulation import WhiteboardState
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import (
    StudentBoardUpdate,
    TeacherBoardUpdate,
)

MAX_WHITEBOARD_SNAPSHOT_BYTES = 2 * 1024 * 1024
ALLOWED_WHITEBOARD_SNAPSHOT_MIMES = frozenset({"image/webp", "image/jpeg", "image/png"})


class SnapshotDecodeError(ValueError):
    """Raised when an inbound base64 whiteboard snapshot violates MIME or size rules."""


class WhiteboardUpdatePayload(BaseModel):
    """Canonical ``whiteboard_update`` payload shared by SSE and Gemini Live WS transports."""

    board_version: int = Field(..., ge=0)
    elements: list[dict[str, Any]] = Field(default_factory=list)
    freehand_strokes: list[dict[str, Any]] = Field(default_factory=list)
    narrated_board: str = ""
    student_actions: list[dict[str, Any]] = Field(default_factory=list)
    focused_element_id: str | None = None
    fallback_triggered: bool = False
    snapshot_file: str | None = None


class WhiteboardConflictPayload(BaseModel):
    """Canonical ``whiteboard_conflict`` payload shared by HTTP 409, SSE, and Live WS."""

    message: str = "Whiteboard version conflict."
    board_version: int = Field(..., ge=0)
    elements: list[dict[str, Any]] = Field(default_factory=list)
    freehand_strokes: list[dict[str, Any]] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class WhiteboardCommitOutcome:
    """Result of committing a whiteboard turn across any transport."""

    conflict: bool
    board_version: int
    update_payload: WhiteboardUpdatePayload | None = None
    conflict_payload: WhiteboardConflictPayload | None = None
    validation_errors: tuple[str, ...] = ()


def decode_whiteboard_snapshot(
    raw_base64: str | None,
    mime_type: str | None = "image/webp",
) -> tuple[bytes | None, str]:
    """Decode and validate an optional base64 whiteboard snapshot (<= 2 MB, allowed MIME)."""
    normalized_mime = str(mime_type or "image/webp").strip().lower()
    if not raw_base64 or not isinstance(raw_base64, str) or not raw_base64.strip():
        return None, normalized_mime
    if normalized_mime not in ALLOWED_WHITEBOARD_SNAPSHOT_MIMES:
        raise SnapshotDecodeError("Unsupported snapshot MIME type")
    try:
        decoded = base64.b64decode(raw_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SnapshotDecodeError("Invalid base64 snapshot payload") from exc
    if not decoded:
        raise SnapshotDecodeError("Decoded snapshot payload is empty")
    if len(decoded) > MAX_WHITEBOARD_SNAPSHOT_BYTES:
        raise SnapshotDecodeError("Snapshot exceeds maximum allowed size of 2 MB")
    return decoded, normalized_mime


def build_whiteboard_conflict_payload(
    state: WhiteboardState,
    message: str = "Whiteboard version conflict.",
) -> WhiteboardConflictPayload:
    """Construct a canonical conflict reconciliation payload from authoritative DB state."""
    return WhiteboardConflictPayload(
        message=message,
        board_version=state.board_version,
        elements=list(state.elements or []),
        freehand_strokes=list(state.freehand_strokes or []),
    )


def build_whiteboard_update_payload(
    state: WhiteboardState,
    *,
    diff_actions: Sequence[WhiteboardAction] = (),
    student_actions: Sequence[WhiteboardAction] = (),
    focused_element_id: str | None = None,
    fallback_triggered: bool = False,
    snapshot_file: str | None = None,
) -> WhiteboardUpdatePayload:
    """Construct a canonical narrated ``WhiteboardUpdatePayload`` from committed DB state."""
    elements = list(state.elements or [])
    strokes = list(state.freehand_strokes or [])
    diff_dicts = [action.model_dump(mode="json", exclude_none=True) for action in diff_actions]
    student_dicts = [action.model_dump(mode="json", exclude_none=True) for action in student_actions]
    narrated = narrate_board(
        elements,
        current_turn_diff=diff_dicts,
        focused_element_id=focused_element_id,
        freehand_stroke_count=len(strokes),
    )
    return WhiteboardUpdatePayload(
        board_version=state.board_version,
        elements=elements,
        freehand_strokes=strokes,
        narrated_board=narrated,
        student_actions=student_dicts,
        focused_element_id=focused_element_id,
        fallback_triggered=fallback_triggered,
        snapshot_file=snapshot_file,
    )


def _resolve_focused_element_id(
    teacher_update: TeacherBoardUpdate | None,
    student_update: StudentBoardUpdate | None,
) -> str | None:
    """Prefer student focus over teacher focus when building a committed update payload."""
    if student_update is not None and student_update.focused_element_id:
        return student_update.focused_element_id
    return teacher_update.focused_element_id if teacher_update is not None else None


def _build_committed_outcome(
    state: WhiteboardState,
    teacher_update: TeacherBoardUpdate | None,
    student_update: StudentBoardUpdate | None,
) -> WhiteboardCommitOutcome:
    """Assemble a non-conflict ``WhiteboardCommitOutcome`` from committed state and updates."""
    student_actions = list(student_update.actions) if student_update is not None else []
    teacher_actions = list(teacher_update.board_diff) if teacher_update is not None else []
    payload = build_whiteboard_update_payload(
        state,
        diff_actions=student_actions or teacher_actions,
        student_actions=student_actions,
        focused_element_id=_resolve_focused_element_id(teacher_update, student_update),
        fallback_triggered=bool(student_update.fallback_triggered) if student_update is not None else False,
        snapshot_file=teacher_update.artifact_key if teacher_update is not None else None,
    )
    return WhiteboardCommitOutcome(
        conflict=False,
        board_version=state.board_version,
        update_payload=payload,
    )


async def commit_board_turn_with_payload(
    database_service: DatabaseService,
    run_id: str,
    *,
    teacher_update: TeacherBoardUpdate | None = None,
    student_update: StudentBoardUpdate | None = None,
    validate_student_targets: bool = False,
) -> WhiteboardCommitOutcome:
    """Atomically validate (when requested), commit board mutations, and build typed payloads."""
    async with database_service.unit_of_work() as uow:
        if validate_student_targets and student_update is not None and student_update.actions:
            await uow.simulation_sessions.lock_session(run_id)
            current_state = await uow.simulation_sessions.get_or_init_whiteboard_state(run_id)
            active_ids = {str(el["id"]) for el in (current_state.elements or []) if el.get("id")}
            errors = validate_actions_against_board(student_update.actions, active_ids)
            if errors:
                return WhiteboardCommitOutcome(
                    conflict=False,
                    board_version=current_state.board_version,
                    validation_errors=tuple(errors),
                )

        commit_result = await uow.simulation_sessions.commit_board_turn(
            run_id,
            teacher_update=teacher_update,
            student_update=student_update,
        )

    if commit_result.conflict:
        return WhiteboardCommitOutcome(
            conflict=True,
            board_version=commit_result.state.board_version,
            conflict_payload=build_whiteboard_conflict_payload(commit_result.state),
        )
    return _build_committed_outcome(commit_result.state, teacher_update, student_update)
