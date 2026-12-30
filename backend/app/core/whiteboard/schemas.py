"""Semantic whiteboard primitives, actions, snapshots, imperfection flags, and JSON Schema builder."""

from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, Any

from pydantic import Base64Bytes, BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

MIN_GROUP_ITEMS = 1
MAX_GROUP_ITEMS = 50
MAX_LINE_COEFF = 100.0
MAX_ACTIONS_PER_TURN = 10
MAX_BOARD_ELEMENTS = 25
MAX_FREEHAND_STROKES = 50
MAX_POINTS_PER_STROKE = 200
MAX_WHITEBOARD_SNAPSHOT_BYTES = 2 * 1024 * 1024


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


class WhiteboardAction(_WhiteboardCommonParams):
    """Single semantic mutation targeting the shared whiteboard."""

    action: WhiteboardActionType
    element_id: str | None = Field(default=None, max_length=64)
    imperfections: list[WhiteboardImperfectionFlag] = Field(default_factory=list)

    @model_validator(mode="after")
    def _require_action_fields(self) -> "WhiteboardAction":
        """Enforce required action-specific fields at construction time."""
        if self.action == WhiteboardActionType.ADD_GROUP and self.item_count is None:
            raise ValueError(f"add_group requires item_count in [{MIN_GROUP_ITEMS}, {MAX_GROUP_ITEMS}]")
        if self.action == WhiteboardActionType.PLOT_LINEAR_EQUATION:
            if self.slope is None:
                raise ValueError("plot_linear_equation requires finite slope in [-100, 100]")
            if self.y_intercept is None:
                raise ValueError("plot_linear_equation requires finite y_intercept in [-100, 100]")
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
