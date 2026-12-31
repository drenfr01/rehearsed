"""Focused blocking ADK whiteboard tools for 1-on-1 Gemini Live sessions."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from google.adk.tools import FunctionTool
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.logging import logger
from app.core.whiteboard.schemas import (
    MAX_ACTIONS_PER_TURN,
    WhiteboardAction,
    WhiteboardActionType,
    WhiteboardPrimitiveKind,
)
from app.core.whiteboard.sketch_compiler import WhiteboardSketchCompiler
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import StudentBoardUpdate
from app.services.whiteboard_service import (
    SketchResolutionOptions,
    commit_board_turn_with_payload,
    resolve_sketch_actions,
)

_MIN_BATCH_COUNT = 1


@dataclass(frozen=True, slots=True)
class LiveWhiteboardToolDeps:
    """Injected runtime dependencies for the Live whiteboard toolset."""

    run_id: str
    student_id: str
    database_service: DatabaseService
    on_board_updated: Callable[[dict[str, Any]], Awaitable[None]]
    sketch_compiler: WhiteboardSketchCompiler | None = None
    representation_rules: str = ""


@dataclass(frozen=True, slots=True)
class _LiveCommitRequest:
    """Bundled parameters for committing one Live tool invocation atomically."""

    tool_name: str
    actions: tuple[WhiteboardAction, ...]
    focused_element_id: str | None = None
    fallback_triggered: bool = False


def _reject(deps: LiveWhiteboardToolDeps, tool_name: str, error: str) -> dict[str, Any]:
    """Log and return a structured validation rejection payload."""
    logger.warning(
        "live_whiteboard_tool_rejected",
        run_id=deps.run_id,
        tool_name=tool_name,
        error=error,
    )
    return {"status": "rejected", "error": error}


def _validate_batch_count(count: int, field_name: str) -> str | None:
    """Validate that a batch count stays within the per-turn action limit."""
    if count < _MIN_BATCH_COUNT or count > MAX_ACTIONS_PER_TURN:
        return f"{field_name} must be between {_MIN_BATCH_COUNT} and {MAX_ACTIONS_PER_TURN}."
    return None


def _indexed_label(prefix: str, index: int, total: int, fallback: str) -> str:
    """Format a numbered label for multi-element batches or plain label for singletons."""
    clean = prefix.strip() or fallback
    return clean if total == 1 else f"{clean} {index}"


async def _commit_live_actions(
    deps: LiveWhiteboardToolDeps,
    lock: asyncio.Lock,
    request: _LiveCommitRequest,
) -> dict[str, Any]:
    """Validate, serialize, and commit one or more student whiteboard actions atomically."""
    turn_id = f"live_tool_{uuid.uuid4().hex[:12]}"
    student_update = StudentBoardUpdate(
        turn_id=turn_id,
        student_id=deps.student_id,
        actions=list(request.actions),
        focused_element_id=request.focused_element_id,
        fallback_triggered=request.fallback_triggered,
    )
    try:
        async with lock:
            outcome = await commit_board_turn_with_payload(
                deps.database_service,
                deps.run_id,
                student_update=student_update,
                validate_student_targets=True,
            )
    except SQLAlchemyError as exc:
        logger.error("live_whiteboard_tool_db_failed", run_id=deps.run_id, tool_name=request.tool_name, error=str(exc))
        return {"status": "error", "error": "Could not save whiteboard change."}

    if outcome.validation_errors:
        return _reject(deps, request.tool_name, "; ".join(outcome.validation_errors))

    logger.info(
        "live_whiteboard_tool_called",
        run_id=deps.run_id,
        tool_name=request.tool_name,
        action_count=len(request.actions),
        board_version=outcome.board_version,
        status="ok",
    )
    if outcome.update_payload is None:
        return {"status": "ok", "board_version": outcome.board_version, "narrated_board": ""}

    payload: dict[str, Any] = {
        "type": "whiteboard_update",
        "turn_id": turn_id,
        **outcome.update_payload.model_dump(mode="json"),
    }
    await deps.on_board_updated(payload)
    return {
        "status": "ok",
        "board_version": outcome.board_version,
        "narrated_board": outcome.update_payload.narrated_board,
    }


async def _validate_and_commit(
    deps: LiveWhiteboardToolDeps,
    lock: asyncio.Lock,
    tool_name: str,
    raw_actions: Sequence[dict[str, Any]],
    *,
    focused_element_id: str | None = None,
) -> dict[str, Any]:
    """Validate raw action dicts with Pydantic before committing atomically."""
    try:
        validated = tuple(
            WhiteboardAction.model_validate({k: v for k, v in raw.items() if v is not None}) for raw in raw_actions
        )
    except ValidationError as exc:
        return _reject(deps, tool_name, str(exc))
    return await _commit_live_actions(
        deps,
        lock,
        _LiveCommitRequest(tool_name=tool_name, actions=validated, focused_element_id=focused_element_id),
    )


def _build_creation_tools(deps: LiveWhiteboardToolDeps, lock: asyncio.Lock) -> list[FunctionTool]:
    """Build focused blocking tools for adding structured math primitives."""

    async def draw_equal_groups(
        group_count: int,
        items_per_group: int,
        label_prefix: str = "Group",
    ) -> dict[str, Any]:
        """Draw one or more equal-group boxes with the given item count in each group.

        Args:
            group_count: Number of separate groups to draw (1..10). Use 4 for 4 separate tanks.
            items_per_group: Number of dots/items inside each group (0..50; 0 draws empty groups).
            label_prefix: Label prefix for each group (e.g., 'Tank' produces 'Tank 1', 'Tank 2').
        """
        if err := _validate_batch_count(group_count, "group_count"):
            return _reject(deps, "draw_equal_groups", err)
        raw_actions = [
            {
                "action": WhiteboardActionType.ADD_GROUP,
                "item_count": items_per_group,
                "label": _indexed_label(label_prefix, idx, group_count, "Group"),
            }
            for idx in range(1, group_count + 1)
        ]
        return await _validate_and_commit(deps, lock, "draw_equal_groups", raw_actions)

    async def add_boxes(count: int = 1, label_prefix: str = "Box") -> dict[str, Any]:
        """Draw one or more empty labeled rectangular containers (such as empty tanks or bins).

        Args:
            count: Number of separate empty boxes to draw (1..10).
            label_prefix: Label prefix for each box (e.g., 'Tank' produces 'Tank 1', 'Tank 2').
        """
        if err := _validate_batch_count(count, "count"):
            return _reject(deps, "add_boxes", err)
        raw_actions = [
            {
                "action": WhiteboardActionType.ADD_BOX,
                "label": _indexed_label(label_prefix, idx, count, "Box"),
            }
            for idx in range(1, count + 1)
        ]
        return await _validate_and_commit(deps, lock, "add_boxes", raw_actions)

    async def add_text_note(text: str, label: str = "Note") -> dict[str, Any]:
        """Write an equation, math expression, or short text note on the whiteboard.

        Args:
            text: Equation or short note text to display (max 240 chars, e.g., '12 ÷ 3 = 4').
            label: Short heading for the note card.
        """
        return await _validate_and_commit(
            deps,
            lock,
            "add_text_note",
            [{"action": WhiteboardActionType.ADD_TEXT_NOTE, "text": text, "label": label}],
        )

    async def plot_linear_equation(slope: float, y_intercept: float, label: str = "Line") -> dict[str, Any]:
        """Plot a linear equation y = slope * x + y_intercept on the coordinate plane.

        Args:
            slope: Line slope (-100..100).
            y_intercept: Line y-intercept (-100..100).
            label: Human-readable label for the line (e.g., 'y = 2/5 x + 1').
        """
        return await _validate_and_commit(
            deps,
            lock,
            "plot_linear_equation",
            [
                {
                    "action": WhiteboardActionType.PLOT_LINEAR_EQUATION,
                    "slope": slope,
                    "y_intercept": y_intercept,
                    "label": label,
                }
            ],
        )

    async def add_array(rows: int, cols: int, label: str = "Array") -> dict[str, Any]:
        """Draw a rectangular rows-by-columns grid array.

        Args:
            rows: Number of rows (1..12).
            cols: Number of columns (1..12).
            label: Human-readable label for the array.
        """
        return await _validate_and_commit(
            deps,
            lock,
            "add_array",
            [{"action": WhiteboardActionType.ADD_ARRAY, "rows": rows, "cols": cols, "label": label}],
        )

    async def add_number_line(
        min_value: float,
        max_value: float,
        marked_values: list[float] | None = None,
        label: str = "Number Line",
    ) -> dict[str, Any]:
        """Draw a number line from min_value to max_value with optional marked points.

        Args:
            min_value: Lower bound (-1000..1000).
            max_value: Upper bound (-1000..1000, strictly greater than min_value).
            marked_values: Optional list of up to 12 numeric points to mark on the line.
            label: Human-readable label for the number line.
        """
        return await _validate_and_commit(
            deps,
            lock,
            "add_number_line",
            [
                {
                    "action": WhiteboardActionType.ADD_NUMBER_LINE,
                    "min_value": min_value,
                    "max_value": max_value,
                    "marked_values": marked_values,
                    "label": label,
                }
            ],
        )

    return [
        FunctionTool(draw_equal_groups),
        FunctionTool(add_boxes),
        FunctionTool(add_text_note),
        FunctionTool(plot_linear_equation),
        FunctionTool(add_array),
        FunctionTool(add_number_line),
    ]


def _build_mutation_tools(deps: LiveWhiteboardToolDeps, lock: asyncio.Lock) -> list[FunctionTool]:
    """Build focused blocking tools for updating, annotating, erasing, and clearing elements."""

    async def update_whiteboard_element(
        element_id: str,
        item_count: int | None = None,
        label: str | None = None,
        text: str | None = None,
        color: str | None = None,
    ) -> dict[str, Any]:
        """Update an existing whiteboard element's item count, label, text, or color.

        Args:
            element_id: Exact element ID from the current board state (e.g., 'el_group_1').
            item_count: Updated item count (0..50) for an equal-group element.
            label: Updated human-readable label.
            text: Updated note text for a text-note element.
            color: Updated stroke/fill color name or hex code.
        """
        is_label_only = label is not None and item_count is None and text is None and color is None
        action_type = WhiteboardActionType.LABEL_ELEMENT if is_label_only else WhiteboardActionType.UPDATE_ELEMENT
        return await _validate_and_commit(
            deps,
            lock,
            "update_whiteboard_element",
            [
                {
                    "action": action_type,
                    "element_id": element_id,
                    "item_count": item_count,
                    "label": label,
                    "text": text,
                    "color": color,
                }
            ],
            focused_element_id=element_id,
        )

    async def annotate_whiteboard_element(
        element_id: str,
        highlight: bool = False,
        color: str | None = None,
        linked_concept: str | None = None,
    ) -> dict[str, Any]:
        """Highlight an existing element or color-link it to a mathematical concept.

        Args:
            element_id: Exact element ID from the current board state.
            highlight: When True, draws a highlight outline around the element.
            color: Optional color name or hex code for the highlight or concept link.
            linked_concept: Optional math concept description to attach to the element.
        """
        actions: list[dict[str, Any]] = []
        if highlight:
            actions.append({"action": WhiteboardActionType.HIGHLIGHT, "element_id": element_id, "color": color})
        if linked_concept is not None or (color is not None and not highlight):
            actions.append(
                {
                    "action": WhiteboardActionType.LINK_COLOR,
                    "element_id": element_id,
                    "color": color,
                    "linked_concept": linked_concept,
                }
            )
        if not actions:
            return _reject(deps, "annotate_whiteboard_element", "Specify highlight=True, color, or linked_concept.")
        return await _validate_and_commit(
            deps,
            lock,
            "annotate_whiteboard_element",
            actions,
            focused_element_id=element_id,
        )

    async def erase_whiteboard_element(element_id: str) -> dict[str, Any]:
        """Remove one existing element from the whiteboard by its exact element ID.

        Args:
            element_id: Exact element ID from the current board state to erase.
        """
        return await _validate_and_commit(
            deps,
            lock,
            "erase_whiteboard_element",
            [{"action": WhiteboardActionType.ERASE, "element_id": element_id}],
        )

    async def clear_whiteboard() -> dict[str, Any]:
        """Erase all elements from the whiteboard to start fresh."""
        return await _validate_and_commit(
            deps,
            lock,
            "clear_whiteboard",
            [{"action": WhiteboardActionType.CLEAR_BOARD}],
        )

    return [
        FunctionTool(update_whiteboard_element),
        FunctionTool(annotate_whiteboard_element),
        FunctionTool(erase_whiteboard_element),
        FunctionTool(clear_whiteboard),
    ]


async def _load_current_elements(deps: LiveWhiteboardToolDeps) -> list[dict[str, Any]] | None:
    """Read current board elements in a short read-only UoW, or ``None`` on DB failure."""
    try:
        async with deps.database_service.unit_of_work() as uow:
            state = await uow.simulation_sessions.get_whiteboard_state(deps.run_id)
    except SQLAlchemyError as exc:
        logger.error("live_whiteboard_load_elements_failed", run_id=deps.run_id, error=str(exc))
        return None
    return list(state.elements or []) if state is not None else []


def _validate_sketch_target(existing: Sequence[dict[str, Any]], element_id: str) -> str | None:
    """Ensure ``element_id`` exists on the board and is a ``sketch`` element."""
    target = next((el for el in existing if el.get("id") == element_id), None)
    if target is None:
        return f"unknown target element_id '{element_id}'"
    if target.get("kind") != WhiteboardPrimitiveKind.SKETCH.value:
        return f"element '{element_id}' is not a sketch"
    return None


async def _compile_and_commit_sketch(
    deps: LiveWhiteboardToolDeps,
    lock: asyncio.Lock,
    tool_name: str,
    action: WhiteboardAction,
    *,
    existing_elements: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Compile one sketch action outside the tool lock and commit atomically."""
    resolved = await resolve_sketch_actions(
        [action],
        deps.sketch_compiler,
        SketchResolutionOptions(
            existing_elements=existing_elements,
            representation_rules=deps.representation_rules,
        ),
    )
    if not resolved.actions:
        return {"status": "error", "error": "Could not compile revised sketch right now."}
    return await _commit_live_actions(
        deps,
        lock,
        _LiveCommitRequest(
            tool_name=tool_name,
            actions=tuple(resolved.actions),
            focused_element_id=action.element_id,
            fallback_triggered=resolved.fallback_triggered,
        ),
    )


def _build_sketch_tools(deps: LiveWhiteboardToolDeps, lock: asyncio.Lock) -> list[FunctionTool]:
    """Build focused blocking tools for intent-compiled freehand-style student sketches."""

    async def draw_sketch(intent: str, label: str = "Sketch") -> dict[str, Any]:
        """Draw a custom hand-sketched math diagram on the whiteboard from a clear description.

        Use this for fraction bars/pies, tape diagrams, tally marks, number bonds, geometry/angles,
        base-ten blocks, open number-line jumps, or word-problem drawings not covered by other tools.

        Args:
            intent: Detailed visual description of what to draw (counts, shading, labels, and any
                intentional student mistake like unequal pieces). Max 300 chars.
            label: Short human-readable heading for the sketch card.
        """
        try:
            action = WhiteboardAction(action=WhiteboardActionType.ADD_SKETCH, intent=intent, label=label)
        except ValidationError as exc:
            return _reject(deps, "draw_sketch", str(exc))
        return await _compile_and_commit_sketch(deps, lock, "draw_sketch", action)

    async def update_sketch(element_id: str, intent: str, label: str | None = None) -> dict[str, Any]:
        """Revise an existing sketch card on the whiteboard based on updated instructions.

        Args:
            element_id: Exact element ID of the sketch to revise (e.g., 'el_sketch_1').
            intent: Updated description of how the revised sketch should look. Max 300 chars.
            label: Optional updated heading for the sketch card.
        """
        try:
            action = WhiteboardAction(
                action=WhiteboardActionType.UPDATE_SKETCH,
                element_id=element_id,
                intent=intent,
                label=label,
            )
        except ValidationError as exc:
            return _reject(deps, "update_sketch", str(exc))
        existing = await _load_current_elements(deps)
        if existing is None:
            return {"status": "error", "error": "Could not load whiteboard state."}
        if err := _validate_sketch_target(existing, element_id):
            return _reject(deps, "update_sketch", err)
        return await _compile_and_commit_sketch(
            deps,
            lock,
            "update_sketch",
            action,
            existing_elements=existing,
        )

    return [FunctionTool(draw_sketch), FunctionTool(update_sketch)]


def build_live_whiteboard_tools(deps: LiveWhiteboardToolDeps) -> list[FunctionTool]:
    """Create the focused, serialized, blocking ADK whiteboard toolset for 1-on-1 Live sessions."""
    lock = asyncio.Lock()
    return [
        *_build_creation_tools(deps, lock),
        *_build_sketch_tools(deps, lock),
        *_build_mutation_tools(deps, lock),
    ]
