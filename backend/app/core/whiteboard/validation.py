"""Whiteboard LLM output validators, dialogue recovery, and soft pedagogical diagnostics."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from app.core.whiteboard.schemas import (
    StudentWhiteboardTurnOutput,
    WhiteboardAction,
    WhiteboardActionType,
    WhiteboardImperfectionFlag,
    WhiteboardPrimitiveKind,
)
from app.utils.json_utils import strip_markdown_json_fence

_CREATE_ACTIONS = frozenset(
    {
        WhiteboardActionType.ADD_GROUP,
        WhiteboardActionType.PLOT_LINEAR_EQUATION,
        WhiteboardActionType.ADD_BOX,
        WhiteboardActionType.ADD_TEXT_NOTE,
        WhiteboardActionType.ADD_ARRAY,
        WhiteboardActionType.ADD_NUMBER_LINE,
        WhiteboardActionType.ADD_SKETCH,
    }
)
_TARGET_REQUIRED_ACTIONS = frozenset(
    {
        WhiteboardActionType.UPDATE_ELEMENT,
        WhiteboardActionType.UPDATE_SKETCH,
        WhiteboardActionType.LABEL_ELEMENT,
        WhiteboardActionType.HIGHLIGHT,
        WhiteboardActionType.LINK_COLOR,
        WhiteboardActionType.ERASE,
    }
)
_DIALOGUE_FIELD_RE = re.compile(r'"dialogue"\s*:\s*"((?:\\.|[^"\\])*)"')


@dataclass(frozen=True, slots=True)
class Tier1ValidationResult:
    """Outcome of Tier-1 structural and board-target validation."""

    ok: bool
    output: StudentWhiteboardTurnOutput | None = None
    errors: list[str] = field(default_factory=list)


def unwrap_whiteboard_dialogue(text: str) -> str:
    """Extract spoken ``dialogue`` from persisted whiteboard JSON, or return ``text`` unchanged."""
    stripped = strip_markdown_json_fence(text)
    if not stripped.startswith("{"):
        return text
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return text
    if isinstance(parsed, dict) and isinstance(parsed.get("dialogue"), str) and "whiteboard_actions" in parsed:
        return parsed["dialogue"].strip() or text
    return text


def _validate_actions_with_ids(
    actions: Sequence[WhiteboardAction],
    active_element_ids: set[str],
) -> tuple[list[str], set[str]]:
    """Validate target IDs sequentially and return ``(errors, resulting_known_ids)``."""
    errors: list[str] = []
    known_ids = set(active_element_ids)
    for idx, action in enumerate(actions):
        if action.action in _TARGET_REQUIRED_ACTIONS and (not action.element_id or action.element_id not in known_ids):
            errors.append(f"action[{idx}]: unknown target element_id '{action.element_id}'")
        if action.action in _CREATE_ACTIONS:
            if action.element_id:
                known_ids.add(action.element_id)
        elif action.action == WhiteboardActionType.CLEAR_BOARD:
            known_ids.clear()
        elif action.action == WhiteboardActionType.ERASE and action.element_id:
            known_ids.discard(action.element_id)
    return errors, known_ids


def validate_actions_against_board(
    actions: Sequence[WhiteboardAction],
    active_element_ids: set[str],
) -> list[str]:
    """Validate action target IDs sequentially against active board elements."""
    errors, _ = _validate_actions_with_ids(actions, active_element_ids)
    return errors


def validate_student_whiteboard_output(
    raw_text: str,
    active_element_ids: set[str],
) -> Tier1ValidationResult:
    """Validate LLM JSON output against Pydantic schema and active board target IDs."""
    cleaned = strip_markdown_json_fence(raw_text)
    try:
        output = StudentWhiteboardTurnOutput.model_validate_json(cleaned)
    except (ValidationError, ValueError) as exc:
        return Tier1ValidationResult(ok=False, errors=[f"invalid_json_schema: {exc}"])

    errors, known_ids = _validate_actions_with_ids(output.whiteboard_actions, active_element_ids)
    if output.focused_element_id and output.focused_element_id not in known_ids:
        errors.append(f"focused_element_id '{output.focused_element_id}' does not exist")
    return Tier1ValidationResult(ok=not errors, output=output if not errors else None, errors=errors)


def extract_fallback_dialogue(raw_text: str) -> str:
    """Recover natural spoken dialogue when structured whiteboard JSON fails validation."""
    cleaned = strip_markdown_json_fence(raw_text)
    match = _DIALOGUE_FIELD_RE.search(cleaned)
    if match:
        try:
            return str(json.loads(f'"{match.group(1)}"')).strip()
        except json.JSONDecodeError:
            return match.group(1).strip()
    if cleaned.startswith("{") and cleaned.endswith("}"):
        return "I tried sketching that on the board, let me explain what I was thinking instead."
    return cleaned.strip() or "Let me explain my thinking."


def _action_pedagogical_flags(action: WhiteboardAction) -> list[str]:
    """Collect soft pedagogical diagnostic flags for a single student action."""
    flags: list[str] = []
    if action.action == WhiteboardActionType.ADD_GROUP and not (action.label or "").strip():
        flags.append("unlabeled_group_added")
    if action.action == WhiteboardActionType.PLOT_LINEAR_EQUATION and action.slope == 0:
        flags.append("zero_slope_line")
    if WhiteboardImperfectionFlag.MISSING_LABELS in action.imperfections:
        flags.append("missing_labels_flag_present")
    if WhiteboardImperfectionFlag.CROSSED_OUT in action.imperfections:
        flags.append("crossed_out_revision")
    return flags


def check_pedagogical_alignment(
    output: StudentWhiteboardTurnOutput,
    *,
    existing_elements: Sequence[dict[str, Any]],
) -> list[str]:
    """Run Tier-2 soft pedagogical diagnostics without dropping student actions."""
    flags: list[str] = []
    group_counts = [
        int(el["params"]["item_count"])
        for el in existing_elements
        if el.get("kind") == WhiteboardPrimitiveKind.EQUAL_GROUPS.value and "item_count" in (el.get("params") or {})
    ]
    for action in output.whiteboard_actions:
        flags.extend(_action_pedagogical_flags(action))
        if action.action == WhiteboardActionType.ADD_GROUP and action.item_count is not None:
            group_counts.append(action.item_count)
    if len(set(group_counts)) > 1:
        flags.append("unequal_group_sizes_detected")
    return list(dict.fromkeys(flags))
