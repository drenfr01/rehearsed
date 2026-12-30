"""ADK ``NON_BLOCKING`` whiteboard tool for 1-on-1 Gemini Live sessions."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from google.adk.tools import FunctionTool
from google.genai import types
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.logging import logger
from app.core.whiteboard.schemas import WhiteboardAction
from app.services.database.base import DatabaseService
from app.services.database.simulation_session import StudentBoardUpdate
from app.services.whiteboard_service import commit_board_turn_with_payload


class NonBlockingFunctionTool(FunctionTool):
    """ADK ``FunctionTool`` marking its Gemini declaration ``Behavior.NON_BLOCKING``."""

    def _get_declaration(self) -> types.FunctionDeclaration | None:
        """Return a copied declaration configured with ``Behavior.NON_BLOCKING``."""
        declaration = super()._get_declaration()
        if declaration is None:
            return None
        declaration.behavior = types.Behavior.NON_BLOCKING
        return declaration


@dataclass(frozen=True, slots=True)
class LiveWhiteboardToolDeps:
    """Injected runtime dependencies for the Live ``draw_on_whiteboard`` tool."""

    run_id: str
    student_id: str
    database_service: DatabaseService
    on_board_updated: Callable[[dict[str, Any]], Awaitable[None]]


async def _commit_live_action(
    deps: LiveWhiteboardToolDeps,
    wb_action: WhiteboardAction,
) -> dict[str, Any]:
    """Validate and commit one student action atomically, then push a WS update frame."""
    turn_id = f"live_tool_{uuid.uuid4().hex[:12]}"
    student_update = StudentBoardUpdate(
        turn_id=turn_id,
        student_id=deps.student_id,
        actions=[wb_action],
        focused_element_id=wb_action.element_id,
        fallback_triggered=False,
    )
    outcome = await commit_board_turn_with_payload(
        deps.database_service,
        deps.run_id,
        student_update=student_update,
        validate_student_targets=True,
    )
    if outcome.validation_errors:
        error_msg = "; ".join(outcome.validation_errors)
        logger.warning("live_whiteboard_tool_target_rejected", run_id=deps.run_id, error=error_msg)
        return {"status": "rejected", "error": error_msg}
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


def build_live_whiteboard_tool(deps: LiveWhiteboardToolDeps) -> NonBlockingFunctionTool:
    """Create a ``NON_BLOCKING`` ADK tool letting a Live student draw while speaking."""

    # ADK FunctionTool requires flat scalar parameters to build the Gemini FunctionDeclaration.
    async def draw_on_whiteboard(  # noqa: PLR0913
        action: str,
        element_id: str | None = None,
        label: str | None = None,
        item_count: int | None = None,
        slope: float | None = None,
        y_intercept: float | None = None,
        color: str | None = None,
        linked_concept: str | None = None,
    ) -> dict[str, Any]:
        """Update the shared whiteboard with a structured math primitive or annotation.

        Args:
            action: One of add_group, plot_linear_equation, update_element,
                label_element, highlight, link_color, erase, clear_board, no_change.
            element_id: Optional target element ID to update, label, highlight, link, or erase.
            label: Human-readable math label for the element.
            item_count: Number of items (1..50) when action is add_group or update_element.
            slope: Line slope (-100..100) when action is plot_linear_equation.
            y_intercept: Line y-intercept (-100..100) when action is plot_linear_equation.
            color: Optional stroke/highlight color name or hex when linking or highlighting.
            linked_concept: Optional math concept description when action is link_color.
        """
        raw: dict[str, Any] = {
            "action": action,
            "element_id": element_id,
            "label": label,
            "item_count": item_count,
            "slope": slope,
            "y_intercept": y_intercept,
            "color": color,
            "linked_concept": linked_concept,
        }
        try:
            wb_action = WhiteboardAction.model_validate({k: v for k, v in raw.items() if v is not None})
        except ValidationError as exc:
            logger.warning("live_whiteboard_tool_validation_failed", run_id=deps.run_id, error=str(exc))
            return {"status": "rejected", "error": str(exc)}
        try:
            return await _commit_live_action(deps, wb_action)
        except SQLAlchemyError as exc:
            logger.error("live_whiteboard_tool_db_failed", run_id=deps.run_id, error=str(exc))
            return {"status": "error", "error": "Could not save whiteboard change."}

    return NonBlockingFunctionTool(draw_on_whiteboard)
