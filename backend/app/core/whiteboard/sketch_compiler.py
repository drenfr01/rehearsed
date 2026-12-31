"""Stateless sketch compiler translating natural-language math intents into vector shapes."""

import asyncio
import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError

from app.core.adk.models import build_thinking_config, parse_structured_json
from app.core.config import settings
from app.core.logging import logger
from app.core.whiteboard.schemas import WhiteboardImperfectionFlag
from app.core.whiteboard.sketch_schemas import (
    MAX_SKETCH_POLYLINE_POINTS,
    MAX_SKETCH_SHAPES,
    MAX_SKETCH_TEXT_LENGTH,
    CompiledSketch,
    SketchShape,
    build_sketch_response_schema,
)
from app.models.agent_llm_config import ThinkingLevel

_SKETCH_COMPILER_SYSTEM_PROMPT = f"""You compile a math student's whiteboard sketch intent into clean 2D vector shapes rendered with rough.js inside a rectangular card (aspect ratio ~1.7:1 wide).

Coordinate system:
- x in [0, 100] (left to right), y in [0, 100] (top to bottom).
- Keep all geometry inside x in [6, 94] and y in [10, 92] so nothing clips.
- Because the card is ~1.7x wider than tall, circles drawn with `ellipse` should use ry ≈ 1.7 * rx (or use `arc` with radius r in % of card height, which renders as a true circle).
- The card title label is already rendered outside this area, so do not duplicate the title unless needed as an internal annotation.

Shape semantics:
- "rect": x, y (top-left), w, h, fill ("none"|"hachure"|"solid"), dashed
- "ellipse": cx, cy, rx, ry, fill, dashed
- "line": x1, y1, x2, y2, dashed
- "arrow": x1, y1, x2, y2 (arrowhead at x2, y2)
- "polyline": points ([[x, y], ...], 2..{MAX_SKETCH_POLYLINE_POINTS} pairs), smooth (curved spline), closed (polygon), fill
- "arc": cx, cy, r (1..48), start_deg, end_deg (end_deg > start_deg, 0=right, 90=down, clockwise), closed_wedge (pie slice), fill
- "text": x, y (center of text), text (<={MAX_SKETCH_TEXT_LENGTH} chars), size ("sm"|"md"|"lg")

Pedagogical fidelity rules:
1. Follow exact counts and intentional student misconceptions literally! If the student asks for 3 UNEQUAL parts, make widths/angles visibly unequal (at least 20% difference). If they ask for 5 dots, draw exactly 5 ellipses.
2. Use fill="hachure" for shaded regions (fraction bars, pie slices, shaded area) so it looks like dry-erase marker shading.
3. Keep labels crisp, short, and positioned with clear spacing so text never overlaps lines or other labels.
4. Use at most {MAX_SKETCH_SHAPES} shapes; prefer simple, clear diagrams a teacher can read at a glance."""

_DEFAULT_TEMPERATURE = 0.1


class SketchCompileError(RuntimeError):
    """Raised when compiling a natural-language sketch intent into vector shapes fails."""


@dataclass(frozen=True, slots=True)
class SketchCompileRequest:
    """Immutable input bundle for compiling or revising a single whiteboard sketch."""

    intent: str
    label: str | None = None
    imperfections: tuple[WhiteboardImperfectionFlag, ...] = ()
    representation_rules: str = ""
    previous_intent: str | None = None
    previous_shapes: tuple[dict[str, Any], ...] = ()
    board_snapshot_bytes: bytes | None = None
    board_snapshot_mime: str = "image/webp"


class WhiteboardSketchCompiler(Protocol):
    """Abstract compiler turning a student's sketch intent into validated vector shapes."""

    async def compile(self, request: SketchCompileRequest) -> Sequence[SketchShape]:
        """Compile ``request`` into a bounded sequence of ``SketchShape`` primitives."""
        ...


def _build_sketch_prompt(request: SketchCompileRequest) -> str:
    """Build the user prompt for compiling a new sketch or revising an existing one."""
    lines: list[str] = []
    if request.label:
        lines.append(f"Card label: {request.label}")
    lines.append(f"Student sketch intent: {request.intent.strip()}")
    if request.imperfections:
        flags = ", ".join(flag.value for flag in request.imperfections)
        lines.append(f"Student hand-drawn imperfection hints: {flags}")
    if request.representation_rules.strip():
        lines.append(f"Scenario representation rules: {request.representation_rules.strip()}")
    if request.board_snapshot_bytes:
        lines.append("Attached image: current shared whiteboard snapshot for visual context.")
    if request.previous_intent or request.previous_shapes:
        lines.append("\nRevision context (update the existing sketch rather than starting unrelated):")
        if request.previous_intent:
            lines.append(f"Previous intent: {request.previous_intent}")
        if request.previous_shapes:
            lines.append(f"Previous shapes JSON: {json.dumps(list(request.previous_shapes), separators=(',', ':'))}")
    return "\n".join(lines)


def _build_contents(request: SketchCompileRequest) -> list[types.Part]:
    """Assemble text prompt plus optional transient board snapshot for vision grounding."""
    parts = [types.Part.from_text(text=_build_sketch_prompt(request))]
    if request.board_snapshot_bytes:
        parts.append(
            types.Part.from_bytes(
                data=request.board_snapshot_bytes,
                mime_type=request.board_snapshot_mime,
            )
        )
    return parts


class GeminiSketchCompiler:
    """Stateless ``WhiteboardSketchCompiler`` backed by a dedicated Gemini model (e.g. ``gemini-helium``)."""

    def __init__(
        self,
        *,
        client: genai.Client,
        model_name: str | None = None,
        timeout_seconds: float | None = None,
        thinking_level: ThinkingLevel = ThinkingLevel.MINIMAL,
    ) -> None:
        """Initialize the compiler with an injected ``genai.Client`` and model settings."""
        self._client = client
        self._model_name = model_name or settings.WHITEBOARD_SKETCH_MODEL
        self._timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.WHITEBOARD_SKETCH_TIMEOUT_SECONDS
        )
        self._thinking_level = thinking_level

    def _build_generate_config(self) -> types.GenerateContentConfig:
        """Build the constrained-decoding generation config for sketch compilation."""
        return types.GenerateContentConfig(
            system_instruction=_SKETCH_COMPILER_SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_json_schema=build_sketch_response_schema(),
            temperature=_DEFAULT_TEMPERATURE,
            max_output_tokens=settings.MAX_OUTPUT_TOKENS_WHITEBOARD_SKETCH,
            thinking_config=build_thinking_config(self._thinking_level, include_thoughts=False),
        )

    async def compile(self, request: SketchCompileRequest) -> list[SketchShape]:
        """Compile ``request`` into validated ``SketchShape`` objects via constrained JSON decoding."""
        start = time.perf_counter()
        try:
            response = await asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=self._model_name,
                    contents=_build_contents(request),
                    config=self._build_generate_config(),
                ),
                timeout=self._timeout_seconds,
            )
            compiled = parse_structured_json(response.text, CompiledSketch)
        except TimeoutError as exc:
            logger.warning(
                "whiteboard_sketch_compile_timeout", model=self._model_name, timeout_s=self._timeout_seconds
            )
            raise SketchCompileError(f"Sketch compilation timed out after {self._timeout_seconds:.1f}s") from exc
        except (ValidationError, ValueError, genai_errors.APIError) as exc:
            logger.warning(
                "whiteboard_sketch_compile_failed",
                model=self._model_name,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            raise SketchCompileError(f"Sketch compilation failed: {exc}") from exc

        logger.info(
            "whiteboard_sketch_compiled",
            model=self._model_name,
            shape_count=len(compiled.shapes),
            elapsed_ms=round((time.perf_counter() - start) * 1000),
            is_revision=bool(request.previous_intent or request.previous_shapes),
        )
        return compiled.shapes
