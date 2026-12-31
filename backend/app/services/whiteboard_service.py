"""Transport-agnostic whiteboard validation, snapshot decoding, and commit orchestration."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.core.logging import logger
from app.core.whiteboard.narrator import narrate_board
from app.core.whiteboard.schemas import (
    MAX_TEXT_NOTE_LENGTH,
    WhiteboardAction,
    WhiteboardActionType,
    WhiteboardPrimitiveKind,
    WhiteboardSnapshot,
    WhiteboardSnapshotMimeType,
)
from app.core.whiteboard.schemas import (
    MAX_WHITEBOARD_SNAPSHOT_BYTES as MAX_WHITEBOARD_SNAPSHOT_BYTES,
)
from app.core.whiteboard.sketch_compiler import (
    SketchCompileError,
    SketchCompileRequest,
    WhiteboardSketchCompiler,
)
from app.core.whiteboard.sketch_schemas import MAX_SKETCHES_PER_TURN
from app.core.whiteboard.validation import validate_actions_against_board
from app.models.simulation import WhiteboardState
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import (
    StudentBoardUpdate,
    TeacherBoardUpdate,
)

ALLOWED_WHITEBOARD_SNAPSHOT_MIMES = frozenset(m.value for m in WhiteboardSnapshotMimeType)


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
    """Decode and validate an optional base64 whiteboard snapshot via ``WhiteboardSnapshot``."""
    try:
        snapshot = WhiteboardSnapshot.model_validate({"data": raw_base64, "mime_type": mime_type})
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = first.get("loc", ())
        if "mime_type" in loc:
            raise SnapshotDecodeError("Unsupported snapshot MIME type") from exc
        if first.get("type") in {"bytes_too_long", "too_long"}:
            raise SnapshotDecodeError("Snapshot exceeds maximum allowed size of 2 MB") from exc
        raise SnapshotDecodeError(str(first.get("msg") or "Invalid base64 snapshot payload")) from exc
    return snapshot.data, snapshot.mime_type.value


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


@dataclass(frozen=True, slots=True)
class WhiteboardUpdateOptions:
    """Bundled per-turn metadata used when constructing a ``WhiteboardUpdatePayload``."""

    diff_actions: Sequence[WhiteboardAction] = ()
    student_actions: Sequence[WhiteboardAction] = ()
    focused_element_id: str | None = None
    focused_by: str = "teacher"
    fallback_triggered: bool = False
    snapshot_file: str | None = None


def build_whiteboard_update_payload(
    state: WhiteboardState,
    options: WhiteboardUpdateOptions | None = None,
) -> WhiteboardUpdatePayload:
    """Construct a canonical narrated ``WhiteboardUpdatePayload`` from committed DB state."""
    opts = options or WhiteboardUpdateOptions()
    elements = list(state.elements or [])
    strokes = list(state.freehand_strokes or [])
    diff_dicts = [action.model_dump(mode="json", exclude_none=True) for action in opts.diff_actions]
    student_dicts = [action.model_dump(mode="json", exclude_none=True) for action in opts.student_actions]
    narrated = narrate_board(
        elements,
        current_turn_diff=diff_dicts,
        focused_element_id=opts.focused_element_id,
        focused_by=opts.focused_by,
        freehand_stroke_count=len(strokes),
    )
    return WhiteboardUpdatePayload(
        board_version=state.board_version,
        elements=elements,
        freehand_strokes=strokes,
        narrated_board=narrated,
        student_actions=student_dicts,
        focused_element_id=opts.focused_element_id,
        fallback_triggered=opts.fallback_triggered,
        snapshot_file=opts.snapshot_file,
    )


def _resolve_focus(
    teacher_update: TeacherBoardUpdate | None,
    student_update: StudentBoardUpdate | None,
) -> tuple[str | None, str]:
    """Return ``(focused_element_id, focused_by)``, preferring student focus when present."""
    if student_update is not None and student_update.focused_element_id:
        return student_update.focused_element_id, "student"
    teacher_focus = teacher_update.focused_element_id if teacher_update is not None else None
    return teacher_focus, "teacher"


def _build_committed_outcome(
    state: WhiteboardState,
    teacher_update: TeacherBoardUpdate | None,
    student_update: StudentBoardUpdate | None,
) -> WhiteboardCommitOutcome:
    """Assemble a non-conflict ``WhiteboardCommitOutcome`` from committed state and updates."""
    student_actions = list(student_update.actions) if student_update is not None else []
    teacher_actions = list(teacher_update.board_diff) if teacher_update is not None else []
    focused_id, focused_by = _resolve_focus(teacher_update, student_update)
    payload = build_whiteboard_update_payload(
        state,
        WhiteboardUpdateOptions(
            diff_actions=student_actions or teacher_actions,
            student_actions=student_actions,
            focused_element_id=focused_id,
            focused_by=focused_by,
            fallback_triggered=bool(student_update.fallback_triggered) if student_update is not None else False,
            snapshot_file=teacher_update.artifact_key if teacher_update is not None else None,
        ),
    )
    return WhiteboardCommitOutcome(
        conflict=False,
        board_version=state.board_version,
        update_payload=payload,
    )


@dataclass(frozen=True, slots=True)
class SketchResolutionOptions:
    """Context passed to the sketch compiler when resolving ``add_sketch`` / ``update_sketch`` ops."""

    existing_elements: Sequence[dict[str, Any]] = ()
    representation_rules: str = ""
    board_snapshot_bytes: bytes | None = None
    board_snapshot_mime: str = "image/webp"


@dataclass(frozen=True, slots=True)
class SketchResolutionResult:
    """Resolved whiteboard actions with compiled sketch shapes and fallback flag."""

    actions: list[WhiteboardAction]
    fallback_triggered: bool = False


def _is_uncompiled_sketch(action: WhiteboardAction) -> bool:
    """Return True when ``action`` is a sketch op that still needs vector compilation."""
    return action.action in (WhiteboardActionType.ADD_SKETCH, WhiteboardActionType.UPDATE_SKETCH) and not action.shapes


def _degrade_sketch_action(action: WhiteboardAction) -> WhiteboardAction | None:
    """Fallback an ``add_sketch`` to a readable ``add_text_note``; drop failed ``update_sketch``."""
    if action.action != WhiteboardActionType.ADD_SKETCH:
        return None
    fallback_text = (action.intent or action.label or "Sketch").strip()[:MAX_TEXT_NOTE_LENGTH]
    return WhiteboardAction(
        action=WhiteboardActionType.ADD_TEXT_NOTE,
        element_id=action.element_id,
        label=action.label or "Sketch",
        text=fallback_text,
        color=action.color,
        imperfections=list(action.imperfections),
    )


def _find_prior_sketch(
    element_id: str | None,
    existing_elements: Sequence[dict[str, Any]],
) -> tuple[str | None, tuple[dict[str, Any], ...]]:
    """Lookup previous intent and shapes for an existing ``sketch`` element."""
    if not element_id:
        return None, ()
    target = next(
        (
            el
            for el in existing_elements
            if el.get("id") == element_id and el.get("kind") == WhiteboardPrimitiveKind.SKETCH.value
        ),
        None,
    )
    if target is None:
        return None, ()
    params = target.get("params") or {}
    prev_intent = str(params["intent"]) if params.get("intent") else None
    return prev_intent, tuple(params.get("shapes") or ())


async def _compile_single_sketch(
    action: WhiteboardAction,
    compiler: WhiteboardSketchCompiler,
    opts: SketchResolutionOptions,
) -> tuple[WhiteboardAction | None, bool]:
    """Compile one sketch action or degrade gracefully on error."""
    prev_intent, prev_shapes = (
        _find_prior_sketch(action.element_id, opts.existing_elements)
        if action.action == WhiteboardActionType.UPDATE_SKETCH
        else (None, ())
    )
    request = SketchCompileRequest(
        intent=action.intent or "",
        label=action.label,
        imperfections=tuple(action.imperfections),
        representation_rules=opts.representation_rules,
        previous_intent=prev_intent,
        previous_shapes=prev_shapes,
        board_snapshot_bytes=opts.board_snapshot_bytes,
        board_snapshot_mime=opts.board_snapshot_mime,
    )
    try:
        shapes = await compiler.compile(request)
    except SketchCompileError:
        logger.warning("whiteboard_sketch_fallback_applied", action=action.action.value, element_id=action.element_id)
        return _degrade_sketch_action(action), True
    return action.model_copy(update={"shapes": list(shapes)}), False


def _plan_sketch_slots(
    actions: Sequence[WhiteboardAction],
    *,
    has_compiler: bool,
) -> tuple[list[WhiteboardAction | None], list[int], bool]:
    """Partition actions into pass-throughs, degraded overflows, and pending compiler indices."""
    slots: list[WhiteboardAction | None] = list(actions)
    pending_indices: list[int] = []
    degraded = False
    for idx, action in enumerate(actions):
        if not _is_uncompiled_sketch(action):
            continue
        if not has_compiler or len(pending_indices) >= MAX_SKETCHES_PER_TURN:
            slots[idx] = _degrade_sketch_action(action)
            degraded = True
        else:
            pending_indices.append(idx)
    return slots, pending_indices, degraded


async def resolve_sketch_actions(
    actions: Sequence[WhiteboardAction],
    compiler: WhiteboardSketchCompiler | None,
    options: SketchResolutionOptions | None = None,
) -> SketchResolutionResult:
    """Compile pending sketch actions concurrently outside DB locks with graceful fallback."""
    slots, pending_indices, fallback = _plan_sketch_slots(actions, has_compiler=compiler is not None)
    if pending_indices and compiler is not None:
        opts = options or SketchResolutionOptions()
        outcomes = await asyncio.gather(
            *(_compile_single_sketch(actions[idx], compiler, opts) for idx in pending_indices)
        )
        for idx, (compiled_action, did_fallback) in zip(pending_indices, outcomes, strict=True):
            slots[idx] = compiled_action
            fallback = fallback or did_fallback

    return SketchResolutionResult(
        actions=[item for item in slots if item is not None],
        fallback_triggered=fallback,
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
