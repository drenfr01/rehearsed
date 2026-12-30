"""Pure deterministic whiteboard reducer and freehand stroke normalizer."""

from collections.abc import Sequence
from typing import Any

from app.core.whiteboard.schemas import (
    MAX_ACTIONS_PER_TURN,
    MAX_BOARD_ELEMENTS,
    MAX_FREEHAND_STROKES,
    WhiteboardAction,
    WhiteboardActionType,
    WhiteboardImperfectionFlag,
    WhiteboardPrimitiveKind,
    normalize_stroke_points,
)


def simplify_freehand_strokes(strokes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cap freehand stroke count and downsample point lists to even ``[x, y]`` pairs."""
    bounded: list[dict[str, Any]] = []
    for raw in list(strokes)[-MAX_FREEHAND_STROKES:]:
        bounded.append(
            {
                "id": str(raw.get("id") or f"stroke_{len(bounded) + 1}"),
                "color": str(raw.get("color") or "#1e293b"),
                "width": max(1.0, min(24.0, float(raw.get("width", 3.0)))),
                "points": normalize_stroke_points(raw.get("points", [])),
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


def _resolve_updated_imperfections(el: dict[str, Any], action: WhiteboardAction) -> list[str] | None:
    """Return updated imperfection flags, clearing ``missing_labels`` when labeling."""
    if action.imperfections:
        return [flag.value for flag in action.imperfections]
    if action.action == WhiteboardActionType.LABEL_ELEMENT and action.label is not None:
        return [
            flag for flag in (el.get("imperfections") or []) if flag != WhiteboardImperfectionFlag.MISSING_LABELS.value
        ]
    return None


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
    updated_imperfections = _resolve_updated_imperfections(el, action)
    if updated_imperfections is not None:
        el["imperfections"] = updated_imperfections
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
