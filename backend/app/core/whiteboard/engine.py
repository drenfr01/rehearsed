"""Pure deterministic whiteboard reducer, freehand simplifier, and two-tier validators."""

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from app.core.whiteboard.schemas import (
    MAX_ACTIONS_PER_TURN,
    MAX_BOARD_ELEMENTS,
    MAX_FREEHAND_STROKES,
    MAX_GROUP_ITEMS,
    MAX_LINE_COEFF,
    MAX_POINTS_PER_STROKE,
    MIN_GROUP_ITEMS,
    StudentWhiteboardTurnOutput,
    WhiteboardAction,
    WhiteboardActionType,
    WhiteboardImperfectionFlag,
    WhiteboardPrimitiveKind,
)
from app.utils.json_utils import strip_markdown_json_fence

_TARGET_REQUIRED_ACTIONS = frozenset(
    {
        WhiteboardActionType.UPDATE_ELEMENT,
        WhiteboardActionType.LABEL_ELEMENT,
        WhiteboardActionType.HIGHLIGHT,
        WhiteboardActionType.LINK_COLOR,
        WhiteboardActionType.ERASE,
    }
)
_DIALOGUE_FIELD_RE = re.compile(r'"dialogue"\s*:\s*"((?:\\.|[^"\\])*)"')


@dataclass(frozen=True, slots=True)
class Tier1ValidationResult:
    """Outcome of Tier-1 hard structural and render-safety validation."""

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


def simplify_freehand_strokes(strokes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cap freehand stroke count and downsample point lists to even ``[x, y]`` pairs."""
    bounded: list[dict[str, Any]] = []
    for raw in list(strokes)[-MAX_FREEHAND_STROKES:]:
        points = [float(p) for p in raw.get("points", [])]
        if len(points) % 2 == 1:
            points = points[:-1]
        if len(points) > MAX_POINTS_PER_STROKE:
            stride = max(2, (len(points) // MAX_POINTS_PER_STROKE) * 2)
            sampled = [v for idx in range(0, len(points), stride) for v in points[idx : idx + 2]]
            points = sampled[:MAX_POINTS_PER_STROKE]
        bounded.append(
            {
                "id": str(raw.get("id") or f"stroke_{len(bounded) + 1}"),
                "color": str(raw.get("color") or "#1e293b"),
                "width": max(1.0, min(24.0, float(raw.get("width", 3.0)))),
                "points": points,
            }
        )
    return bounded


def _next_element_id(elements: Sequence[dict[str, Any]], kind: WhiteboardPrimitiveKind) -> str:
    """Generate a deterministic unique element ID for a newly added primitive."""
    existing = {str(el.get("id", "")) for el in elements}
    prefix = "el_group" if kind == WhiteboardPrimitiveKind.EQUAL_GROUPS else "el_line"
    idx = len(elements) + 1
    while f"{prefix}_{idx}" in existing:
        idx += 1
    return f"{prefix}_{idx}"


def _build_new_element(
    elements: Sequence[dict[str, Any]],
    action: WhiteboardAction,
    *,
    kind: WhiteboardPrimitiveKind,
    actor_id: str,
    turn_index: int,
) -> dict[str, Any]:
    """Construct a server-stamped primitive dict from an add/plot action."""
    element_id = action.element_id or _next_element_id(elements, kind)
    params: dict[str, Any] = {}
    if kind == WhiteboardPrimitiveKind.EQUAL_GROUPS:
        params["item_count"] = action.item_count if action.item_count is not None else 1
    else:
        params["slope"] = action.slope if action.slope is not None else 1.0
        params["y_intercept"] = action.y_intercept if action.y_intercept is not None else 0.0
    if action.label is not None:
        params["label"] = action.label
    if action.color is not None:
        params["color"] = action.color
    if action.linked_concept is not None:
        params["linked_concept"] = action.linked_concept
    return {
        "id": element_id,
        "kind": kind.value,
        "created_by": actor_id,
        "created_at_turn": turn_index,
        "last_modified_by": actor_id,
        "last_modified_at_turn": turn_index,
        "params": params,
        "imperfections": [flag.value for flag in action.imperfections],
    }


def _apply_param_updates(params: dict[str, Any], action: WhiteboardAction) -> None:
    """Copy non-null numeric/string fields from an ``update_element`` action into ``params``."""
    for key, value in (
        ("item_count", action.item_count),
        ("slope", action.slope),
        ("y_intercept", action.y_intercept),
        ("label", action.label),
        ("color", action.color),
    ):
        if value is not None:
            params[key] = value


def _mutate_element(
    el: dict[str, Any],
    action: WhiteboardAction,
    *,
    actor_id: str,
    turn_index: int,
) -> None:
    """Apply an in-place attribute mutation to a copied element dict."""
    params = dict(el.get("params") or {})
    if action.action == WhiteboardActionType.UPDATE_ELEMENT:
        _apply_param_updates(params, action)
    elif action.action == WhiteboardActionType.LABEL_ELEMENT and action.label is not None:
        params["label"] = action.label
    elif action.action == WhiteboardActionType.HIGHLIGHT:
        params["highlighted"] = True
        if action.color is not None:
            params["highlight_color"] = action.color
    elif action.action == WhiteboardActionType.LINK_COLOR:
        if action.color is not None:
            params["color"] = action.color
        if action.linked_concept is not None:
            params["linked_concept"] = action.linked_concept
    el["params"] = params
    if action.imperfections:
        el["imperfections"] = [flag.value for flag in action.imperfections]
    el["last_modified_by"] = actor_id
    el["last_modified_at_turn"] = turn_index


def _apply_single_action(
    items: list[dict[str, Any]],
    action: WhiteboardAction,
    *,
    actor_id: str,
    turn_index: int,
) -> list[dict[str, Any]]:
    """Apply one semantic action to the mutable element list."""
    if action.action == WhiteboardActionType.NO_CHANGE:
        return items
    if action.action == WhiteboardActionType.CLEAR_BOARD:
        return []
    if action.action == WhiteboardActionType.ERASE:
        return [el for el in items if el.get("id") != action.element_id]
    if action.action in (WhiteboardActionType.ADD_GROUP, WhiteboardActionType.PLOT_LINEAR_EQUATION):
        if len(items) >= MAX_BOARD_ELEMENTS:
            return items
        kind = (
            WhiteboardPrimitiveKind.EQUAL_GROUPS
            if action.action == WhiteboardActionType.ADD_GROUP
            else WhiteboardPrimitiveKind.COORDINATE_PLANE
        )
        items.append(_build_new_element(items, action, kind=kind, actor_id=actor_id, turn_index=turn_index))
        return items
    for el in items:
        if el.get("id") == action.element_id:
            _mutate_element(el, action, actor_id=actor_id, turn_index=turn_index)
            break
    return items


def apply_board_ops(
    elements: Sequence[dict[str, Any]],
    ops: Sequence[WhiteboardAction],
    *,
    actor_id: str,
    turn_index: int,
) -> list[dict[str, Any]]:
    """Reduce a sequence of semantic actions onto ``elements`` without mutating inputs."""
    items = [dict(el, params=dict(el.get("params") or {})) for el in elements]
    for action in ops[:MAX_ACTIONS_PER_TURN]:
        items = _apply_single_action(items, action, actor_id=actor_id, turn_index=turn_index)
    return items


def _check_action_bounds(idx: int, action: WhiteboardAction, known_ids: set[str]) -> list[str]:
    """Validate structural bounds and target ID existence for a single action."""
    errors: list[str] = []
    if action.action == WhiteboardActionType.ADD_GROUP:
        count = action.item_count
        if count is None or not (MIN_GROUP_ITEMS <= count <= MAX_GROUP_ITEMS):
            errors.append(f"action[{idx}]: add_group requires item_count in [{MIN_GROUP_ITEMS}, {MAX_GROUP_ITEMS}]")
    if action.action == WhiteboardActionType.PLOT_LINEAR_EQUATION:
        slope, intercept = action.slope, action.y_intercept
        if slope is None or not math.isfinite(slope) or abs(slope) > MAX_LINE_COEFF:
            errors.append(f"action[{idx}]: plot_linear_equation requires finite slope in [-100, 100]")
        if intercept is None or not math.isfinite(intercept) or abs(intercept) > MAX_LINE_COEFF:
            errors.append(f"action[{idx}]: plot_linear_equation requires finite y_intercept in [-100, 100]")
    if action.action in _TARGET_REQUIRED_ACTIONS:
        if not action.element_id or action.element_id not in known_ids:
            errors.append(f"action[{idx}]: unknown target element_id '{action.element_id}'")
    return errors


def validate_actions_against_board(
    actions: Sequence[WhiteboardAction],
    active_element_ids: set[str],
) -> list[str]:
    """Validate action bounds and target IDs sequentially against active board elements."""
    errors: list[str] = []
    known_ids = set(active_element_ids)
    for idx, action in enumerate(actions):
        errors.extend(_check_action_bounds(idx, action, known_ids))
        if action.action in (WhiteboardActionType.ADD_GROUP, WhiteboardActionType.PLOT_LINEAR_EQUATION):
            if action.element_id:
                known_ids.add(action.element_id)
        elif action.action == WhiteboardActionType.CLEAR_BOARD:
            known_ids.clear()
        elif action.action == WhiteboardActionType.ERASE and action.element_id:
            known_ids.discard(action.element_id)
    return errors


def _final_known_ids(actions: Sequence[WhiteboardAction], active_element_ids: set[str]) -> set[str]:
    """Compute the set of known element IDs after applying ``actions``."""
    known_ids = set(active_element_ids)
    for action in actions:
        if action.action in (WhiteboardActionType.ADD_GROUP, WhiteboardActionType.PLOT_LINEAR_EQUATION):
            if action.element_id:
                known_ids.add(action.element_id)
        elif action.action == WhiteboardActionType.CLEAR_BOARD:
            known_ids.clear()
        elif action.action == WhiteboardActionType.ERASE and action.element_id:
            known_ids.discard(action.element_id)
    return known_ids


def validate_student_whiteboard_output(
    raw_text: str,
    active_element_ids: set[str],
) -> Tier1ValidationResult:
    """Validate LLM JSON output against Tier-1 structural and render-safety rules."""
    cleaned = strip_markdown_json_fence(raw_text)
    try:
        parsed_json = json.loads(cleaned)
        output = StudentWhiteboardTurnOutput.model_validate(parsed_json)
    except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as exc:
        return Tier1ValidationResult(ok=False, errors=[f"invalid_json_schema: {exc}"])

    errors: list[str] = []
    if not output.dialogue.strip():
        errors.append("dialogue must not be empty")
    errors.extend(validate_actions_against_board(output.whiteboard_actions, active_element_ids))
    known_ids = _final_known_ids(output.whiteboard_actions, active_element_ids)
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
    representation_rules: str,
    existing_elements: Sequence[dict[str, Any]],
) -> list[str]:
    """Run Tier-2 soft pedagogical diagnostics without dropping student actions."""
    del representation_rules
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
