"""Pure deterministic whiteboard reducer and freehand stroke normalizer."""

from collections.abc import Callable, Sequence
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


_ACTION_TO_KIND: dict[WhiteboardActionType, WhiteboardPrimitiveKind] = {
    WhiteboardActionType.ADD_GROUP: WhiteboardPrimitiveKind.EQUAL_GROUPS,
    WhiteboardActionType.PLOT_LINEAR_EQUATION: WhiteboardPrimitiveKind.COORDINATE_PLANE,
    WhiteboardActionType.ADD_BOX: WhiteboardPrimitiveKind.BOX,
    WhiteboardActionType.ADD_TEXT_NOTE: WhiteboardPrimitiveKind.TEXT_NOTE,
    WhiteboardActionType.ADD_ARRAY: WhiteboardPrimitiveKind.ARRAY,
    WhiteboardActionType.ADD_NUMBER_LINE: WhiteboardPrimitiveKind.NUMBER_LINE,
    WhiteboardActionType.ADD_SKETCH: WhiteboardPrimitiveKind.SKETCH,
}

_KIND_PREFIXES: dict[WhiteboardPrimitiveKind, str] = {
    WhiteboardPrimitiveKind.EQUAL_GROUPS: "el_group",
    WhiteboardPrimitiveKind.COORDINATE_PLANE: "el_line",
    WhiteboardPrimitiveKind.BOX: "el_box",
    WhiteboardPrimitiveKind.TEXT_NOTE: "el_note",
    WhiteboardPrimitiveKind.ARRAY: "el_array",
    WhiteboardPrimitiveKind.NUMBER_LINE: "el_nline",
    WhiteboardPrimitiveKind.SKETCH: "el_sketch",
}


def _next_element_id(elements: Sequence[dict[str, Any]], kind: WhiteboardPrimitiveKind) -> str:
    """Generate a deterministic unique element ID for a newly added primitive."""
    existing = {str(el.get("id", "")) for el in elements}
    prefix = _KIND_PREFIXES[kind]
    idx = len(elements) + 1
    while f"{prefix}_{idx}" in existing:
        idx += 1
    return f"{prefix}_{idx}"


def _number_line_params(action: WhiteboardAction) -> dict[str, Any]:
    """Build parameter dict for a ``number_line`` element."""
    params: dict[str, Any] = {
        "min_value": action.min_value if action.min_value is not None else 0.0,
        "max_value": action.max_value if action.max_value is not None else 10.0,
    }
    if action.marked_values is not None:
        params["marked_values"] = list(action.marked_values)
    return params


def _dump_sketch_shapes(action: WhiteboardAction) -> list[dict[str, Any]]:
    """Serialize compiled ``SketchShape`` models into JSON-safe dictionaries."""
    return [shape.model_dump(mode="json") for shape in (action.shapes or ())]


def _sketch_params(action: WhiteboardAction) -> dict[str, Any]:
    """Build parameter dict for a ``sketch`` element."""
    return {
        "intent": (action.intent or "").strip(),
        "shapes": _dump_sketch_shapes(action),
    }


_KIND_PARAM_BUILDERS: dict[WhiteboardPrimitiveKind, Callable[[WhiteboardAction], dict[str, Any]]] = {
    WhiteboardPrimitiveKind.EQUAL_GROUPS: lambda a: {"item_count": a.item_count if a.item_count is not None else 0},
    WhiteboardPrimitiveKind.COORDINATE_PLANE: lambda a: {
        "slope": a.slope if a.slope is not None else 1.0,
        "y_intercept": a.y_intercept if a.y_intercept is not None else 0.0,
    },
    WhiteboardPrimitiveKind.TEXT_NOTE: lambda a: {"text": (a.text or "").strip()},
    WhiteboardPrimitiveKind.ARRAY: lambda a: {"rows": a.rows or 1, "cols": a.cols or 1},
    WhiteboardPrimitiveKind.NUMBER_LINE: _number_line_params,
    WhiteboardPrimitiveKind.SKETCH: _sketch_params,
}


def _build_kind_params(kind: WhiteboardPrimitiveKind, action: WhiteboardAction) -> dict[str, Any]:
    """Populate kind-specific required mathematical parameters for a new element."""
    builder = _KIND_PARAM_BUILDERS.get(kind)
    return builder(action) if builder is not None else {}


def _build_new_element(
    elements: Sequence[dict[str, Any]],
    action: WhiteboardAction,
    *,
    kind: WhiteboardPrimitiveKind,
    actor_id: str,
    turn_index: int,
) -> dict[str, Any]:
    """Construct a server-stamped primitive dict from a create action."""
    element_id = action.element_id or _next_element_id(elements, kind)
    params = _build_kind_params(kind, action)
    for key, value in (
        ("label", action.label),
        ("color", action.color),
        ("linked_concept", action.linked_concept),
    ):
        if value is not None:
            params[key] = value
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
    """Copy non-null fields from an ``update_element`` action into ``params``."""
    updates = (
        ("item_count", action.item_count),
        ("slope", action.slope),
        ("y_intercept", action.y_intercept),
        ("text", action.text.strip() if action.text is not None else None),
        ("rows", action.rows),
        ("cols", action.cols),
        ("min_value", action.min_value),
        ("max_value", action.max_value),
        ("marked_values", list(action.marked_values) if action.marked_values is not None else None),
        ("label", action.label),
        ("color", action.color),
    )
    for key, value in updates:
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


def _apply_sketch_updates(params: dict[str, Any], action: WhiteboardAction) -> None:
    """Copy non-null fields from an ``update_sketch`` action into ``params``."""
    params["intent"] = (action.intent or "").strip()
    if action.shapes is not None:
        params["shapes"] = _dump_sketch_shapes(action)
    if action.label is not None:
        params["label"] = action.label
    if action.color is not None:
        params["color"] = action.color


def _apply_annotation_updates(params: dict[str, Any], action: WhiteboardAction) -> None:
    """Apply label, highlight, or color-link updates onto ``params``."""
    if action.action == WhiteboardActionType.LABEL_ELEMENT and action.label is not None:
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


def _mutate_element(
    el: dict[str, Any],
    action: WhiteboardAction,
    *,
    actor_id: str,
    turn_index: int,
) -> None:
    """Apply an in-place attribute mutation to a copied element dict."""
    if action.action == WhiteboardActionType.UPDATE_SKETCH and el.get("kind") != WhiteboardPrimitiveKind.SKETCH.value:
        return
    params = dict(el.get("params") or {})
    if action.action == WhiteboardActionType.UPDATE_ELEMENT:
        _apply_param_updates(params, action)
    elif action.action == WhiteboardActionType.UPDATE_SKETCH:
        _apply_sketch_updates(params, action)
    else:
        _apply_annotation_updates(params, action)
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
    new_kind = _ACTION_TO_KIND.get(action.action)
    if new_kind is not None:
        if len(items) >= MAX_BOARD_ELEMENTS:
            return items
        items.append(_build_new_element(items, action, kind=new_kind, actor_id=actor_id, turn_index=turn_index))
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
