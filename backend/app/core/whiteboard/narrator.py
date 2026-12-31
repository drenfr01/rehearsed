"""Deterministic mathematical BoardNarrator for user-turn context and ARIA live regions."""

from collections.abc import Sequence
from typing import Any

from app.core.whiteboard.schemas import WhiteboardPrimitiveKind


def _format_number(value: Any) -> str:
    """Format whole floats without trailing ``.0`` for concise board narration."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _describe_element_body(kind: str, label: str, el_id: str, owner: str, params: dict[str, Any]) -> str:
    """Build the core prose description for a single primitive element."""
    if kind == WhiteboardPrimitiveKind.EQUAL_GROUPS.value:
        count = params.get("item_count", "?")
        return f"equal group '{label}' ({el_id}) with {count} items (by {owner})"
    if kind == WhiteboardPrimitiveKind.COORDINATE_PLANE.value:
        slope = params.get("slope", 0)
        intercept = params.get("y_intercept", 0)
        return f"line '{label}' ({el_id}): y = {slope}x + {intercept} (by {owner})"
    if kind == WhiteboardPrimitiveKind.BOX.value:
        return f"box '{label}' ({el_id}) (by {owner})"
    if kind == WhiteboardPrimitiveKind.TEXT_NOTE.value:
        text = str(params.get("text") or "")
        return f"note '{label}' ({el_id}): \"{text}\" (by {owner})"
    if kind == WhiteboardPrimitiveKind.ARRAY.value:
        rows = int(params.get("rows", 1))
        cols = int(params.get("cols", 1))
        return f"array '{label}' ({el_id}) {rows}x{cols} ({rows * cols} cells) (by {owner})"
    if kind == WhiteboardPrimitiveKind.NUMBER_LINE.value:
        min_v = _format_number(params.get("min_value", 0))
        max_v = _format_number(params.get("max_value", 10))
        marked = params.get("marked_values") or []
        marks_text = ", marked at " + ", ".join(_format_number(v) for v in marked) if marked else ""
        return f"number line '{label}' ({el_id}) from {min_v} to {max_v}{marks_text} (by {owner})"
    if kind == WhiteboardPrimitiveKind.SKETCH.value:
        intent = str(params.get("intent") or "")
        return f"sketch '{label}' ({el_id}): \"{intent}\" (by {owner})"
    return f"element '{label}' ({el_id}, {kind}, by {owner})"


def _describe_element(el: dict[str, Any], *, is_focused: bool, focused_by: str = "teacher") -> str:
    """Format a single structured element into concise mathematical prose."""
    el_id = str(el.get("id", "unknown"))
    kind = str(el.get("kind", ""))
    params = el.get("params") or {}
    owner = str(el.get("created_by", "unknown"))
    label = str(params.get("label") or el_id)
    body = _describe_element_body(kind, label, el_id, owner, params)

    tags: list[str] = []
    if is_focused:
        tags.append("pinned by teacher this turn" if focused_by == "teacher" else f"focused by {focused_by} this turn")
    if params.get("highlighted"):
        tags.append("highlighted")
    if params.get("linked_concept"):
        tags.append(f"linked to {params['linked_concept']}")
    imperfections = el.get("imperfections") or []
    if imperfections:
        tags.append("imperfections: " + ", ".join(str(i) for i in imperfections))
    return f"{body} [{'; '.join(tags)}]" if tags else body


def _describe_diff(diff: Sequence[dict[str, Any]]) -> str:
    """Summarize semantic actions performed during the current turn."""
    parts: list[str] = []
    for item in diff:
        action = str(item.get("action", "update"))
        target = item.get("element_id") or item.get("label") or ""
        parts.append(f"{action}({target})" if target else action)
    return ", ".join(parts)


def narrate_board(
    elements: Sequence[dict[str, Any]],
    *,
    current_turn_diff: Sequence[dict[str, Any]] = (),
    focused_element_id: str | None = None,
    focused_by: str = "teacher",
    freehand_stroke_count: int = 0,
) -> str:
    """Compile a deterministic, cache-local summary of board state and current-turn changes."""
    sections: list[str] = []
    focused_found = False
    if not elements:
        sections.append("Board has no structured elements yet.")
    else:
        described: list[str] = []
        for el in elements:
            is_focused = bool(focused_element_id and el.get("id") == focused_element_id)
            focused_found = focused_found or is_focused
            described.append(_describe_element(el, is_focused=is_focused, focused_by=focused_by))
        sections.append(f"Board contains {len(elements)} element(s): " + "; ".join(described) + ".")

    if current_turn_diff:
        sections.append("Current turn changes: " + _describe_diff(current_turn_diff) + ".")
    if focused_element_id and not focused_found:
        actor_label = "Teacher" if focused_by == "teacher" else focused_by.capitalize()
        sections.append(f"{actor_label} focused element '{focused_element_id}'.")
    if freehand_stroke_count > 0:
        sections.append(f"Freehand ink strokes present: {freehand_stroke_count}.")
    return " ".join(sections)
