"""Semantic whiteboard primitives, actions, imperfection flags, and JSON Schema builder."""

from collections.abc import Sequence
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

MIN_GROUP_ITEMS = 1
MAX_GROUP_ITEMS = 50
MAX_LINE_COEFF = 100.0
MAX_ACTIONS_PER_TURN = 10
MAX_BOARD_ELEMENTS = 25
MAX_FREEHAND_STROKES = 50
MAX_POINTS_PER_STROKE = 200


class WhiteboardPrimitiveKind(StrEnum):
    """V1 deterministic structured whiteboard primitive types."""

    EQUAL_GROUPS = "equal_groups"
    COORDINATE_PLANE = "coordinate_plane"


class WhiteboardActionType(StrEnum):
    """Finite set of semantic whiteboard mutations emitted by teachers or students."""

    ADD_GROUP = "add_group"
    PLOT_LINEAR_EQUATION = "plot_linear_equation"
    UPDATE_ELEMENT = "update_element"
    LABEL_ELEMENT = "label_element"
    HIGHLIGHT = "highlight"
    LINK_COLOR = "link_color"
    ERASE = "erase"
    CLEAR_BOARD = "clear_board"
    NO_CHANGE = "no_change"


class WhiteboardImperfectionFlag(StrEnum):
    """Optional authentic hand-drawn student imperfection markers."""

    MISSING_LABELS = "missing_labels"
    UNEQUAL_SPACING = "unequal_spacing"
    CROSSED_OUT = "crossed_out"


class MathemaTikzErrorCategory(StrEnum):
    """Offline evaluation error taxonomy mirroring MathemaTikZ categories."""

    SPATIAL_PLACEMENT = "spatial_placement"
    GEOMETRIC_OR_PROPORTIONAL_CONSTRAINT = "geometric_or_proportional_constraint"
    PEDAGOGICAL_DIAGRAM_CONVENTION = "pedagogical_diagram_convention"
    MATHEMATICAL_RELATIONSHIP_PRESERVATION = "mathematical_relationship_preservation"


class WhiteboardElementParams(BaseModel):
    """Typed parameters stored on structured whiteboard primitives."""

    model_config = ConfigDict(extra="allow")

    item_count: int | None = Field(default=None, ge=MIN_GROUP_ITEMS, le=MAX_GROUP_ITEMS)
    slope: float | None = Field(default=None, ge=-MAX_LINE_COEFF, le=MAX_LINE_COEFF)
    y_intercept: float | None = Field(default=None, ge=-MAX_LINE_COEFF, le=MAX_LINE_COEFF)
    label: str | None = Field(default=None, max_length=120)
    color: str | None = Field(default=None, max_length=32)
    highlighted: bool | None = None
    highlight_color: str | None = Field(default=None, max_length=32)
    linked_concept: str | None = Field(default=None, max_length=120)


class WhiteboardElement(BaseModel):
    """Server-authoritative structured whiteboard element with authorship metadata."""

    id: str = Field(..., min_length=1, max_length=64)
    kind: WhiteboardPrimitiveKind
    created_by: str = Field(..., min_length=1, max_length=64)
    created_at_turn: int = Field(default=0, ge=0)
    last_modified_by: str = Field(..., min_length=1, max_length=64)
    last_modified_at_turn: int = Field(default=0, ge=0)
    params: WhiteboardElementParams = Field(default_factory=WhiteboardElementParams)
    imperfections: list[WhiteboardImperfectionFlag] = Field(default_factory=list)


class FreehandStroke(BaseModel):
    """Simplified teacher freehand ink stroke stored in normalized virtual coords."""

    id: str = Field(..., min_length=1, max_length=64)
    color: str = Field(default="#1e293b", max_length=32)
    width: float = Field(default=3.0, ge=1.0, le=24.0)
    points: list[float] = Field(default_factory=list)


class WhiteboardAction(BaseModel):
    """Single semantic mutation targeting the shared whiteboard."""

    action: WhiteboardActionType
    element_id: str | None = Field(default=None, max_length=64)
    label: str | None = Field(default=None, max_length=120)
    item_count: int | None = Field(default=None, ge=MIN_GROUP_ITEMS, le=MAX_GROUP_ITEMS)
    slope: float | None = Field(default=None, ge=-MAX_LINE_COEFF, le=MAX_LINE_COEFF)
    y_intercept: float | None = Field(default=None, ge=-MAX_LINE_COEFF, le=MAX_LINE_COEFF)
    color: str | None = Field(default=None, max_length=32)
    linked_concept: str | None = Field(default=None, max_length=120)
    imperfections: list[WhiteboardImperfectionFlag] = Field(default_factory=list)


class StudentWhiteboardTurnOutput(BaseModel):
    """Constrained-decoded student turn payload (``dialogue`` first, no reasoning field)."""

    dialogue: str = Field(..., min_length=1, max_length=2000)
    whiteboard_actions: list[WhiteboardAction] = Field(default_factory=list, max_length=MAX_ACTIONS_PER_TURN)
    focused_element_id: str | None = Field(default=None, max_length=64)


def build_turn_response_schema(active_element_ids: Sequence[str]) -> dict[str, Any]:
    """Build a Gemini constrained-decoding JSON Schema for a whiteboard-enabled turn."""
    action_props: dict[str, Any] = {
        "action": {"type": "string", "enum": [m.value for m in WhiteboardActionType]},
        "element_id": {"type": "string"},
        "label": {"type": "string"},
        "item_count": {"type": "integer", "minimum": MIN_GROUP_ITEMS, "maximum": MAX_GROUP_ITEMS},
        "slope": {"type": "number", "minimum": -MAX_LINE_COEFF, "maximum": MAX_LINE_COEFF},
        "y_intercept": {"type": "number", "minimum": -MAX_LINE_COEFF, "maximum": MAX_LINE_COEFF},
        "color": {"type": "string"},
        "linked_concept": {"type": "string"},
        "imperfections": {
            "type": "array",
            "items": {"type": "string", "enum": [m.value for m in WhiteboardImperfectionFlag]},
        },
    }
    focus_schema: dict[str, Any] = {"type": "string", "nullable": True}
    if active_element_ids:
        focus_schema["enum"] = list(dict.fromkeys(active_element_ids))

    return {
        "type": "object",
        "properties": {
            "dialogue": {"type": "string"},
            "whiteboard_actions": {
                "type": "array",
                "maxItems": MAX_ACTIONS_PER_TURN,
                "items": {
                    "type": "object",
                    "properties": action_props,
                    "required": ["action"],
                },
            },
            "focused_element_id": focus_schema,
        },
        "required": ["dialogue", "whiteboard_actions"],
    }
