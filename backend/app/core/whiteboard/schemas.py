"""Semantic whiteboard primitives, actions, snapshots, imperfection flags, and JSON Schema builder."""

from collections.abc import Callable, Sequence
from enum import StrEnum
from typing import Annotated, Any

from pydantic import Base64Bytes, BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from app.core.whiteboard.sketch_schemas import (
    MAX_SKETCH_INTENT_LENGTH,
    MAX_SKETCH_SHAPES,
    SketchShape,
)

MIN_GROUP_ITEMS = 0
MAX_GROUP_ITEMS = 50
MIN_ARRAY_DIM = 1
MAX_ARRAY_DIM = 12
MAX_NUMBER_LINE_BOUND = 1000.0
MAX_NUMBER_LINE_MARKS = 12
MAX_TEXT_NOTE_LENGTH = 240
MAX_LINE_COEFF = 100.0
MAX_ACTIONS_PER_TURN = 10
MAX_BOARD_ELEMENTS = 25
MAX_FREEHAND_STROKES = 50
MAX_POINTS_PER_STROKE = 200
MAX_WHITEBOARD_SNAPSHOT_BYTES = 2 * 1024 * 1024


class WhiteboardPrimitiveKind(StrEnum):
    """Deterministic structured whiteboard primitive types."""

    EQUAL_GROUPS = "equal_groups"
    COORDINATE_PLANE = "coordinate_plane"
    BOX = "box"
    TEXT_NOTE = "text_note"
    ARRAY = "array"
    NUMBER_LINE = "number_line"
    SKETCH = "sketch"


class WhiteboardActionType(StrEnum):
    """Finite set of semantic whiteboard mutations emitted by teachers or students."""

    ADD_GROUP = "add_group"
    PLOT_LINEAR_EQUATION = "plot_linear_equation"
    ADD_BOX = "add_box"
    ADD_TEXT_NOTE = "add_text_note"
    ADD_ARRAY = "add_array"
    ADD_NUMBER_LINE = "add_number_line"
    ADD_SKETCH = "add_sketch"
    UPDATE_SKETCH = "update_sketch"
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


class WhiteboardSnapshotMimeType(StrEnum):
    """Supported MIME types for downscaled whiteboard canvas snapshots."""

    WEBP = "image/webp"
    JPEG = "image/jpeg"
    PNG = "image/png"


def _empty_str_to_none(value: Any) -> Any:
    """Coerce blank/whitespace-only strings to ``None`` before base64 decoding."""
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


def _normalize_snapshot_mime(value: Any) -> Any:
    """Normalize optional snapshot MIME input to lowercase before ``StrEnum`` validation."""
    if value is None:
        return WhiteboardSnapshotMimeType.WEBP
    if isinstance(value, str):
        return value.strip().lower()
    return value


NormalizedSnapshotMimeType = Annotated[WhiteboardSnapshotMimeType, BeforeValidator(_normalize_snapshot_mime)]
OptionalSnapshotBytes = Annotated[
    Annotated[Base64Bytes, Field(min_length=1, max_length=MAX_WHITEBOARD_SNAPSHOT_BYTES)] | None,
    BeforeValidator(_empty_str_to_none),
]


class WhiteboardSnapshot(BaseModel):
    """Validated optional whiteboard canvas snapshot decoded at the API/WS boundary."""

    data: OptionalSnapshotBytes = None
    mime_type: NormalizedSnapshotMimeType = WhiteboardSnapshotMimeType.WEBP


def normalize_stroke_points(points: Sequence[float]) -> list[float]:
    """Keep even ``[x, y]`` coordinate pairs and downsample to ``MAX_POINTS_PER_STROKE``."""
    coords = [float(p) for p in points]
    if len(coords) % 2 == 1:
        coords = coords[:-1]
    if len(coords) > MAX_POINTS_PER_STROKE:
        stride = max(2, (len(coords) // MAX_POINTS_PER_STROKE) * 2)
        sampled = [v for idx in range(0, len(coords), stride) for v in coords[idx : idx + 2]]
        coords = sampled[:MAX_POINTS_PER_STROKE]
    return coords


class _WhiteboardCommonParams(BaseModel):
    """Shared typed mathematical parameters for whiteboard primitives and actions."""

    model_config = ConfigDict(allow_inf_nan=False)

    item_count: int | None = Field(default=None, ge=MIN_GROUP_ITEMS, le=MAX_GROUP_ITEMS)
    slope: float | None = Field(default=None, ge=-MAX_LINE_COEFF, le=MAX_LINE_COEFF)
    y_intercept: float | None = Field(default=None, ge=-MAX_LINE_COEFF, le=MAX_LINE_COEFF)
    text: str | None = Field(default=None, max_length=MAX_TEXT_NOTE_LENGTH)
    rows: int | None = Field(default=None, ge=MIN_ARRAY_DIM, le=MAX_ARRAY_DIM)
    cols: int | None = Field(default=None, ge=MIN_ARRAY_DIM, le=MAX_ARRAY_DIM)
    min_value: float | None = Field(default=None, ge=-MAX_NUMBER_LINE_BOUND, le=MAX_NUMBER_LINE_BOUND)
    max_value: float | None = Field(default=None, ge=-MAX_NUMBER_LINE_BOUND, le=MAX_NUMBER_LINE_BOUND)
    marked_values: list[float] | None = Field(default=None, max_length=MAX_NUMBER_LINE_MARKS)
    intent: str | None = Field(default=None, max_length=MAX_SKETCH_INTENT_LENGTH)
    shapes: list[SketchShape] | None = Field(default=None, max_length=MAX_SKETCH_SHAPES)
    label: str | None = Field(default=None, max_length=120)
    color: str | None = Field(default=None, max_length=32)
    linked_concept: str | None = Field(default=None, max_length=120)


class WhiteboardElementParams(_WhiteboardCommonParams):
    """Typed parameters stored on structured whiteboard primitives."""

    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    highlighted: bool | None = None
    highlight_color: str | None = Field(default=None, max_length=32)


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

    model_config = ConfigDict(allow_inf_nan=False)

    id: str = Field(..., min_length=1, max_length=64)
    color: str = Field(default="#1e293b", max_length=32)
    width: float = Field(default=3.0, ge=1.0, le=24.0)
    points: list[float] = Field(default_factory=list)

    @field_validator("points")
    @classmethod
    def _cap_and_pair_points(cls, value: list[float]) -> list[float]:
        """Ensure stroke points form even ``[x, y]`` pairs within ``MAX_POINTS_PER_STROKE``."""
        return normalize_stroke_points(value)


def _validate_group_fields(action: "WhiteboardAction") -> None:
    """Ensure ``add_group`` specifies a valid item count."""
    if action.item_count is None:
        raise ValueError(f"add_group requires item_count in [{MIN_GROUP_ITEMS}, {MAX_GROUP_ITEMS}]")


def _validate_linear_fields(action: "WhiteboardAction") -> None:
    """Ensure ``plot_linear_equation`` includes finite slope and y-intercept."""
    if action.slope is None:
        raise ValueError("plot_linear_equation requires finite slope in [-100, 100]")
    if action.y_intercept is None:
        raise ValueError("plot_linear_equation requires finite y_intercept in [-100, 100]")


def _validate_text_note_fields(action: "WhiteboardAction") -> None:
    """Ensure ``add_text_note`` specifies non-empty text."""
    if not (action.text or "").strip():
        raise ValueError("add_text_note requires non-empty text")


def _validate_array_fields(action: "WhiteboardAction") -> None:
    """Ensure ``add_array`` specifies both row and column dimensions."""
    if action.rows is None or action.cols is None:
        raise ValueError(f"add_array requires rows and cols in [{MIN_ARRAY_DIM}, {MAX_ARRAY_DIM}]")


def _validate_number_line_fields(action: "WhiteboardAction") -> None:
    """Ensure ``add_number_line`` provides an ordered numeric range."""
    if action.min_value is None or action.max_value is None:
        raise ValueError("add_number_line requires min_value and max_value")
    if action.min_value >= action.max_value:
        raise ValueError("add_number_line requires min_value < max_value")


def _validate_sketch_fields(action: "WhiteboardAction") -> None:
    """Ensure ``add_sketch`` and ``update_sketch`` include a non-empty natural-language intent."""
    if not (action.intent or "").strip():
        raise ValueError(f"{action.action.value} requires non-empty intent")


def _validate_update_element_fields(action: "WhiteboardAction") -> None:
    """Ensure ``update_element`` preserves ordered number-line bounds when both are set."""
    if action.min_value is not None and action.max_value is not None and action.min_value >= action.max_value:
        raise ValueError("update_element requires min_value < max_value")


_ACTION_FIELD_VALIDATORS: dict[WhiteboardActionType, Callable[["WhiteboardAction"], None]] = {
    WhiteboardActionType.ADD_GROUP: _validate_group_fields,
    WhiteboardActionType.PLOT_LINEAR_EQUATION: _validate_linear_fields,
    WhiteboardActionType.ADD_TEXT_NOTE: _validate_text_note_fields,
    WhiteboardActionType.ADD_ARRAY: _validate_array_fields,
    WhiteboardActionType.ADD_NUMBER_LINE: _validate_number_line_fields,
    WhiteboardActionType.ADD_SKETCH: _validate_sketch_fields,
    WhiteboardActionType.UPDATE_SKETCH: _validate_sketch_fields,
    WhiteboardActionType.UPDATE_ELEMENT: _validate_update_element_fields,
}


class WhiteboardAction(_WhiteboardCommonParams):
    """Single semantic mutation targeting the shared whiteboard."""

    action: WhiteboardActionType
    element_id: str | None = Field(default=None, max_length=64)
    imperfections: list[WhiteboardImperfectionFlag] = Field(default_factory=list)

    @model_validator(mode="after")
    def _require_action_fields(self) -> "WhiteboardAction":
        """Enforce required action-specific fields at construction time."""
        validator = _ACTION_FIELD_VALIDATORS.get(self.action)
        if validator is not None:
            validator(self)
        return self


class StudentWhiteboardTurnOutput(BaseModel):
    """Constrained-decoded student turn payload (``dialogue`` first, no reasoning field)."""

    dialogue: str = Field(..., min_length=1, max_length=2000)
    whiteboard_actions: list[WhiteboardAction] = Field(default_factory=list, max_length=MAX_ACTIONS_PER_TURN)
    focused_element_id: str | None = Field(default=None, max_length=64)

    @field_validator("dialogue")
    @classmethod
    def _require_non_blank_dialogue(cls, value: str) -> str:
        """Reject whitespace-only spoken dialogue."""
        if not value.strip():
            raise ValueError("dialogue must not be empty")
        return value


def build_turn_response_schema(active_element_ids: Sequence[str]) -> dict[str, Any]:
    """Build a Gemini constrained-decoding JSON Schema for a whiteboard-enabled turn."""
    action_props: dict[str, Any] = {
        "action": {"type": "string", "enum": [m.value for m in WhiteboardActionType]},
        "element_id": {"type": "string"},
        "label": {"type": "string"},
        "item_count": {"type": "integer", "minimum": MIN_GROUP_ITEMS, "maximum": MAX_GROUP_ITEMS},
        "slope": {"type": "number", "minimum": -MAX_LINE_COEFF, "maximum": MAX_LINE_COEFF},
        "y_intercept": {"type": "number", "minimum": -MAX_LINE_COEFF, "maximum": MAX_LINE_COEFF},
        "text": {"type": "string", "maxLength": MAX_TEXT_NOTE_LENGTH},
        "rows": {"type": "integer", "minimum": MIN_ARRAY_DIM, "maximum": MAX_ARRAY_DIM},
        "cols": {"type": "integer", "minimum": MIN_ARRAY_DIM, "maximum": MAX_ARRAY_DIM},
        "min_value": {"type": "number", "minimum": -MAX_NUMBER_LINE_BOUND, "maximum": MAX_NUMBER_LINE_BOUND},
        "max_value": {"type": "number", "minimum": -MAX_NUMBER_LINE_BOUND, "maximum": MAX_NUMBER_LINE_BOUND},
        "marked_values": {
            "type": "array",
            "maxItems": MAX_NUMBER_LINE_MARKS,
            "items": {"type": "number"},
        },
        "intent": {"type": "string", "maxLength": MAX_SKETCH_INTENT_LENGTH},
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
