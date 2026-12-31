"""Typed vector sketch DSL models and Vertex-safe JSON schema for whiteboard sketches."""

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_SKETCH_INTENT_LENGTH = 300
MAX_SKETCH_SHAPES = 32
MAX_SKETCH_POLYLINE_POINTS = 20
MAX_SKETCH_TEXT_LENGTH = 40
MAX_SKETCHES_PER_TURN = 2


class SketchFillStyle(StrEnum):
    """Supported dry-erase fill styles for rough.js sketch primitives."""

    NONE = "none"
    HACHURE = "hachure"
    SOLID = "solid"


class SketchTextSize(StrEnum):
    """Relative label size tiers inside a sketch card."""

    SM = "sm"
    MD = "md"
    LG = "lg"


class SketchShapeKind(StrEnum):
    """Finite set of vector shape types emitted by the whiteboard sketch compiler."""

    RECT = "rect"
    ELLIPSE = "ellipse"
    LINE = "line"
    ARROW = "arrow"
    POLYLINE = "polyline"
    ARC = "arc"
    TEXT = "text"


Coord = Annotated[float, Field(ge=0.0, le=100.0)]


class SketchRect(BaseModel):
    """Axis-aligned rectangle in normalized ``0..100`` card coordinates."""

    model_config = ConfigDict(allow_inf_nan=False)

    kind: Literal["rect"] = "rect"
    x: Coord
    y: Coord
    w: Annotated[float, Field(gt=0.0, le=100.0)]
    h: Annotated[float, Field(gt=0.0, le=100.0)]
    fill: SketchFillStyle = SketchFillStyle.NONE
    dashed: bool = False


class SketchEllipse(BaseModel):
    """Ellipse or circle in normalized ``0..100`` card coordinates."""

    model_config = ConfigDict(allow_inf_nan=False)

    kind: Literal["ellipse"] = "ellipse"
    cx: Coord
    cy: Coord
    rx: Annotated[float, Field(gt=0.0, le=50.0)]
    ry: Annotated[float, Field(gt=0.0, le=50.0)]
    fill: SketchFillStyle = SketchFillStyle.NONE
    dashed: bool = False


class SketchLine(BaseModel):
    """Straight line segment in normalized ``0..100`` card coordinates."""

    model_config = ConfigDict(allow_inf_nan=False)

    kind: Literal["line"] = "line"
    x1: Coord
    y1: Coord
    x2: Coord
    y2: Coord
    dashed: bool = False


class SketchArrow(BaseModel):
    """Directed arrow from ``(x1, y1)`` to ``(x2, y2)`` in normalized card coordinates."""

    model_config = ConfigDict(allow_inf_nan=False)

    kind: Literal["arrow"] = "arrow"
    x1: Coord
    y1: Coord
    x2: Coord
    y2: Coord


class SketchPolyline(BaseModel):
    """Open path, smooth curve, or closed polygon in normalized card coordinates."""

    model_config = ConfigDict(allow_inf_nan=False)

    kind: Literal["polyline"] = "polyline"
    points: list[tuple[float, float]] = Field(..., min_length=2, max_length=MAX_SKETCH_POLYLINE_POINTS)
    smooth: bool = False
    closed: bool = False
    fill: SketchFillStyle = SketchFillStyle.NONE

    @field_validator("points")
    @classmethod
    def _clamp_points(cls, value: list[tuple[float, float]]) -> list[tuple[float, float]]:
        """Clamp polyline point coordinates safely into ``[0.0, 100.0]``."""
        return [(max(0.0, min(100.0, float(x))), max(0.0, min(100.0, float(y)))) for x, y in value]


class SketchArc(BaseModel):
    """Circular arc or pie wedge in normalized card coordinates."""

    model_config = ConfigDict(allow_inf_nan=False)

    kind: Literal["arc"] = "arc"
    cx: Coord
    cy: Coord
    r: Annotated[float, Field(gt=0.0, le=50.0)]
    start_deg: Annotated[float, Field(ge=-360.0, le=360.0)]
    end_deg: Annotated[float, Field(ge=-360.0, le=720.0)]
    closed_wedge: bool = False
    fill: SketchFillStyle = SketchFillStyle.NONE


class SketchText(BaseModel):
    """Centered text annotation inside a sketch card."""

    model_config = ConfigDict(allow_inf_nan=False)

    kind: Literal["text"] = "text"
    x: Coord
    y: Coord
    text: str = Field(..., min_length=1, max_length=MAX_SKETCH_TEXT_LENGTH)
    size: SketchTextSize = SketchTextSize.MD


SketchShape = Annotated[
    SketchRect | SketchEllipse | SketchLine | SketchArrow | SketchPolyline | SketchArc | SketchText,
    Field(discriminator="kind"),
]


class CompiledSketch(BaseModel):
    """Validated vector shape payload emitted by the whiteboard sketch compiler."""

    model_config = ConfigDict(allow_inf_nan=False)

    shapes: list[SketchShape] = Field(..., min_length=1, max_length=MAX_SKETCH_SHAPES)


_FILL_ENUM = [m.value for m in SketchFillStyle]
_TEXT_SIZE_ENUM = [m.value for m in SketchTextSize]


def _shape_variant_schemas() -> list[dict[str, Any]]:
    """Build per-kind JSON Schema variants accepted by Vertex AI constrained decoding."""
    return [
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": [SketchShapeKind.RECT.value]},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "w": {"type": "number"},
                "h": {"type": "number"},
                "fill": {"type": "string", "enum": _FILL_ENUM},
                "dashed": {"type": "boolean"},
            },
            "required": ["kind", "x", "y", "w", "h"],
        },
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": [SketchShapeKind.ELLIPSE.value]},
                "cx": {"type": "number"},
                "cy": {"type": "number"},
                "rx": {"type": "number"},
                "ry": {"type": "number"},
                "fill": {"type": "string", "enum": _FILL_ENUM},
                "dashed": {"type": "boolean"},
            },
            "required": ["kind", "cx", "cy", "rx", "ry"],
        },
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": [SketchShapeKind.LINE.value]},
                "x1": {"type": "number"},
                "y1": {"type": "number"},
                "x2": {"type": "number"},
                "y2": {"type": "number"},
                "dashed": {"type": "boolean"},
            },
            "required": ["kind", "x1", "y1", "x2", "y2"],
        },
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": [SketchShapeKind.ARROW.value]},
                "x1": {"type": "number"},
                "y1": {"type": "number"},
                "x2": {"type": "number"},
                "y2": {"type": "number"},
            },
            "required": ["kind", "x1", "y1", "x2", "y2"],
        },
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": [SketchShapeKind.POLYLINE.value]},
                "points": {
                    "type": "array",
                    "items": {"type": "array", "items": {"type": "number"}},
                },
                "smooth": {"type": "boolean"},
                "closed": {"type": "boolean"},
                "fill": {"type": "string", "enum": _FILL_ENUM},
            },
            "required": ["kind", "points"],
        },
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": [SketchShapeKind.ARC.value]},
                "cx": {"type": "number"},
                "cy": {"type": "number"},
                "r": {"type": "number"},
                "start_deg": {"type": "number"},
                "end_deg": {"type": "number"},
                "closed_wedge": {"type": "boolean"},
                "fill": {"type": "string", "enum": _FILL_ENUM},
            },
            "required": ["kind", "cx", "cy", "r", "start_deg", "end_deg"],
        },
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": [SketchShapeKind.TEXT.value]},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "text": {"type": "string"},
                "size": {"type": "string", "enum": _TEXT_SIZE_ENUM},
            },
            "required": ["kind", "x", "y", "text"],
        },
    ]


def build_sketch_response_schema() -> dict[str, Any]:
    """Build a Vertex-compatible discriminated ``anyOf`` JSON Schema for ``CompiledSketch``."""
    return {
        "type": "object",
        "properties": {
            "shapes": {
                "type": "array",
                "items": {"anyOf": _shape_variant_schemas()},
            }
        },
        "required": ["shapes"],
    }
