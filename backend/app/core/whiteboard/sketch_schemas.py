"""Typed vector sketch DSL models and Vertex-safe JSON schema for whiteboard sketches."""

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_SKETCH_INTENT_LENGTH = 300
MAX_SKETCH_SHAPES = 32
MAX_SKETCH_POLYLINE_POINTS = 20
MAX_SKETCH_TEXT_LENGTH = 40
MAX_SKETCHES_PER_TURN = 2

SKETCH_USE_CASES_SUMMARY = (
    "fraction bars/pies, tape diagrams, tally marks, number bonds, geometry/angles, "
    "base-ten blocks, open number-line jumps, or word-problem drawings"
)

_POSITIVE_MIN_BOUND = 0.5
_VERTEX_STRIPPED_KEYS = frozenset(
    {"$defs", "title", "default", "description", "discriminator", "additionalProperties"}
)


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


class _SketchShapeBase(BaseModel):
    """Shared base model rejecting NaN/Inf across all vector sketch primitives."""

    model_config = ConfigDict(allow_inf_nan=False)


class SketchRect(_SketchShapeBase):
    """Axis-aligned rectangle in normalized ``0..100`` card coordinates."""

    kind: Literal["rect"] = "rect"
    x: Coord
    y: Coord
    w: Annotated[float, Field(gt=0.0, le=100.0)]
    h: Annotated[float, Field(gt=0.0, le=100.0)]
    fill: SketchFillStyle = SketchFillStyle.NONE
    dashed: bool = False


class SketchEllipse(_SketchShapeBase):
    """Ellipse or circle in normalized ``0..100`` card coordinates."""

    kind: Literal["ellipse"] = "ellipse"
    cx: Coord
    cy: Coord
    rx: Annotated[float, Field(gt=0.0, le=50.0)]
    ry: Annotated[float, Field(gt=0.0, le=50.0)]
    fill: SketchFillStyle = SketchFillStyle.NONE
    dashed: bool = False


class SketchLine(_SketchShapeBase):
    """Straight line segment in normalized ``0..100`` card coordinates."""

    kind: Literal["line"] = "line"
    x1: Coord
    y1: Coord
    x2: Coord
    y2: Coord
    dashed: bool = False


class SketchArrow(_SketchShapeBase):
    """Directed arrow from ``(x1, y1)`` to ``(x2, y2)`` in normalized card coordinates."""

    kind: Literal["arrow"] = "arrow"
    x1: Coord
    y1: Coord
    x2: Coord
    y2: Coord


class SketchPolyline(_SketchShapeBase):
    """Open path, smooth curve, or closed polygon in normalized card coordinates."""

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


class SketchArc(_SketchShapeBase):
    """Circular arc or pie wedge in normalized card coordinates."""

    kind: Literal["arc"] = "arc"
    cx: Coord
    cy: Coord
    r: Annotated[float, Field(gt=0.0, le=50.0)]
    start_deg: Annotated[float, Field(ge=-360.0, le=360.0)]
    end_deg: Annotated[float, Field(ge=-360.0, le=720.0)]
    closed_wedge: bool = False
    fill: SketchFillStyle = SketchFillStyle.NONE

    @model_validator(mode="after")
    def _require_positive_sweep(self) -> "SketchArc":
        """Reject degenerate or inverted arcs where ``end_deg <= start_deg``."""
        if self.end_deg <= self.start_deg:
            raise ValueError("arc requires end_deg > start_deg")
        return self


class SketchText(_SketchShapeBase):
    """Centered text annotation inside a sketch card."""

    kind: Literal["text"] = "text"
    x: Coord
    y: Coord
    text: str = Field(..., min_length=1, max_length=MAX_SKETCH_TEXT_LENGTH)
    size: SketchTextSize = SketchTextSize.MD


SketchShape = Annotated[
    SketchRect | SketchEllipse | SketchLine | SketchArrow | SketchPolyline | SketchArc | SketchText,
    Field(discriminator="kind"),
]


class CompiledSketch(_SketchShapeBase):
    """Validated vector shape payload emitted by the whiteboard sketch compiler."""

    shapes: list[SketchShape] = Field(..., min_length=1, max_length=MAX_SKETCH_SHAPES)


def _resolve_ref(ref: str, defs: dict[str, Any]) -> dict[str, Any]:
    """Resolve a local JSON Schema ``#/$defs/<Name>`` pointer."""
    name = ref.removeprefix("#/$defs/")
    return defs[name]


def _normalize_schema_entry(key: str, val: Any, defs: dict[str, Any]) -> tuple[str, Any]:
    """Normalize a single JSON Schema key/value pair for Vertex AI compatibility."""
    if key == "const":
        return "enum", [val]
    if key == "exclusiveMinimum":
        return "minimum", max(float(val), _POSITIVE_MIN_BOUND)
    if key == "oneOf":
        return "anyOf", [_to_vertex_schema(item, defs) for item in val]
    if key == "properties" and isinstance(val, dict):
        return key, {prop: _to_vertex_schema(sub, defs) for prop, sub in val.items()}
    return key, _to_vertex_schema(val, defs)


def _ensure_kind_required(schema: dict[str, Any]) -> dict[str, Any]:
    """Ensure shape variant schemas always include ``kind`` in ``required``."""
    props = schema.get("properties")
    if isinstance(props, dict) and "kind" in props:
        required = list(schema.get("required") or [])
        if "kind" not in required:
            schema["required"] = ["kind", *required]
    return schema


def _to_vertex_schema(node: Any, defs: dict[str, Any]) -> Any:
    """Recursively inline ``$defs`` and strip Pydantic keywords unsupported by Vertex AI."""
    if isinstance(node, list):
        return [_to_vertex_schema(item, defs) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        return _to_vertex_schema(_resolve_ref(node["$ref"], defs), defs)
    if "prefixItems" in node:
        return {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}

    cleaned = dict(
        _normalize_schema_entry(key, val, defs) for key, val in node.items() if key not in _VERTEX_STRIPPED_KEYS
    )
    return _ensure_kind_required(cleaned)


def build_sketch_response_schema() -> dict[str, Any]:
    """Derive a Vertex-compatible ``anyOf`` JSON Schema directly from ``CompiledSketch``."""
    raw = CompiledSketch.model_json_schema()
    defs = raw.get("$defs") or {}
    return _to_vertex_schema(raw, defs)
