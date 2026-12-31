import {
  SketchArc,
  SketchArrow,
  SketchEllipse,
  SketchFillStyle,
  SketchLine,
  SketchPolyline,
  SketchRect,
  SketchShape,
  SketchText,
  SketchTextSize,
} from '@core/models/whiteboard.model';
import { GroupBox } from '@core/utils/whiteboard.util';
import Konva from 'konva';
import rough from 'roughjs';
import type { RoughCanvas } from 'roughjs/bin/canvas';
import type { Options as RoughOptions } from 'roughjs/bin/core';

const SKETCH_PAD_X = 12;
const SKETCH_PAD_TOP = 34;
const SKETCH_PAD_BOTTOM = 12;
const ARROW_HEAD_LENGTH = 10;
const ARROW_HEAD_ANGLE_RAD = 0.5;

const TEXT_SIZE_PX: Record<SketchTextSize, number> = {
  sm: 12,
  md: 15,
  lg: 19,
};

interface SketchViewport {
  readonly offsetX: number;
  readonly offsetY: number;
  readonly width: number;
  readonly height: number;
}

interface DrawContext {
  readonly rc: RoughCanvas;
  readonly ctx: CanvasRenderingContext2D;
  readonly vp: SketchViewport;
  readonly color: string;
  readonly roughness: number;
}

function px(vp: SketchViewport, value: number): number {
  return vp.offsetX + (value / 100) * vp.width;
}

function py(vp: SketchViewport, value: number): number {
  return vp.offsetY + (value / 100) * vp.height;
}

function buildRoughOptions(
  dc: DrawContext,
  fill: SketchFillStyle | undefined,
  dashed: boolean | undefined,
): RoughOptions {
  const opts: RoughOptions = {
    stroke: dc.color,
    strokeWidth: 2,
    roughness: dc.roughness,
  };
  if (dashed) {
    opts.strokeLineDash = [6, 4];
  }
  if (fill && fill !== 'none') {
    opts.fill = dc.color;
    opts.fillStyle = fill === 'solid' ? 'solid' : 'hachure';
    opts.hachureGap = 5;
  }
  return opts;
}

function drawRect(dc: DrawContext, shape: SketchRect): void {
  const opts = buildRoughOptions(dc, shape.fill, shape.dashed);
  dc.rc.rectangle(
    px(dc.vp, shape.x),
    py(dc.vp, shape.y),
    (shape.w / 100) * dc.vp.width,
    (shape.h / 100) * dc.vp.height,
    opts,
  );
}

function drawEllipse(dc: DrawContext, shape: SketchEllipse): void {
  const opts = buildRoughOptions(dc, shape.fill, shape.dashed);
  dc.rc.ellipse(
    px(dc.vp, shape.cx),
    py(dc.vp, shape.cy),
    ((shape.rx * 2) / 100) * dc.vp.width,
    ((shape.ry * 2) / 100) * dc.vp.height,
    opts,
  );
}

function drawLine(dc: DrawContext, shape: SketchLine): void {
  const opts = buildRoughOptions(dc, undefined, shape.dashed);
  dc.rc.line(
    px(dc.vp, shape.x1),
    py(dc.vp, shape.y1),
    px(dc.vp, shape.x2),
    py(dc.vp, shape.y2),
    opts,
  );
}

function drawArrow(dc: DrawContext, shape: SketchArrow): void {
  const x1 = px(dc.vp, shape.x1);
  const y1 = py(dc.vp, shape.y1);
  const x2 = px(dc.vp, shape.x2);
  const y2 = py(dc.vp, shape.y2);
  if (Math.hypot(x2 - x1, y2 - y1) < 1) {
    return;
  }
  const opts = buildRoughOptions(dc, undefined, false);
  dc.rc.line(x1, y1, x2, y2, opts);
  const angle = Math.atan2(y2 - y1, x2 - x1);
  for (const offset of [-ARROW_HEAD_ANGLE_RAD, ARROW_HEAD_ANGLE_RAD]) {
    dc.rc.line(
      x2,
      y2,
      x2 - ARROW_HEAD_LENGTH * Math.cos(angle + offset),
      y2 - ARROW_HEAD_LENGTH * Math.sin(angle + offset),
      opts,
    );
  }
}

function drawPolyline(dc: DrawContext, shape: SketchPolyline): void {
  if (shape.points.length < 2) {
    return;
  }
  const pts: [number, number][] = shape.points.map(([x, y]) => [px(dc.vp, x), py(dc.vp, y)]);
  const opts = buildRoughOptions(dc, shape.fill, false);
  if (shape.closed) {
    dc.rc.polygon(pts, opts);
  } else if (shape.smooth) {
    dc.rc.curve(pts, opts);
  } else {
    dc.rc.linearPath(pts, opts);
  }
}

function drawArc(dc: DrawContext, shape: SketchArc): void {
  if (shape.end_deg <= shape.start_deg) {
    return;
  }
  const diameter = ((shape.r * 2) / 100) * Math.min(dc.vp.width, dc.vp.height);
  const startRad = (shape.start_deg * Math.PI) / 180;
  const endRad = (shape.end_deg * Math.PI) / 180;
  const opts = buildRoughOptions(dc, shape.fill, false);
  dc.rc.arc(
    px(dc.vp, shape.cx),
    py(dc.vp, shape.cy),
    diameter,
    diameter,
    startRad,
    endRad,
    Boolean(shape.closed_wedge),
    opts,
  );
}

function drawText(dc: DrawContext, shape: SketchText): void {
  const fontSize = TEXT_SIZE_PX[shape.size ?? 'md'] ?? TEXT_SIZE_PX.md;
  const x = px(dc.vp, shape.x);
  const y = py(dc.vp, shape.y);
  dc.ctx.save();
  dc.ctx.font = `bold ${fontSize}px system-ui, -apple-system, sans-serif`;
  dc.ctx.textAlign = 'center';
  dc.ctx.textBaseline = 'middle';
  dc.ctx.lineWidth = 3;
  dc.ctx.strokeStyle = 'rgba(255, 255, 255, 0.85)';
  dc.ctx.strokeText(shape.text, x, y, dc.vp.width);
  dc.ctx.fillStyle = '#0f172a';
  dc.ctx.fillText(shape.text, x, y, dc.vp.width);
  dc.ctx.restore();
}

function drawSketchShape(dc: DrawContext, shape: SketchShape): void {
  switch (shape.kind) {
    case 'rect':
      drawRect(dc, shape);
      break;
    case 'ellipse':
      drawEllipse(dc, shape);
      break;
    case 'line':
      drawLine(dc, shape);
      break;
    case 'arrow':
      drawArrow(dc, shape);
      break;
    case 'polyline':
      drawPolyline(dc, shape);
      break;
    case 'arc':
      drawArc(dc, shape);
      break;
    case 'text':
      drawText(dc, shape);
      break;
  }
}

export function buildSketchCanvasImage(
  box: GroupBox,
  shapes: readonly SketchShape[],
  color: string,
  roughness: number,
): Konva.Image {
  const offscreen = document.createElement('canvas');
  offscreen.width = box.width;
  offscreen.height = box.height;
  const ctx = offscreen.getContext('2d');
  if (ctx) {
    const dc: DrawContext = {
      rc: rough.canvas(offscreen),
      ctx,
      vp: {
        offsetX: SKETCH_PAD_X,
        offsetY: SKETCH_PAD_TOP,
        width: Math.max(40, box.width - SKETCH_PAD_X * 2),
        height: Math.max(40, box.height - SKETCH_PAD_TOP - SKETCH_PAD_BOTTOM),
      },
      color,
      roughness,
    };
    for (const shape of shapes) {
      drawSketchShape(dc, shape);
    }
  }
  return new Konva.Image({
    image: offscreen,
    x: box.x,
    y: box.y,
    width: box.width,
    height: box.height,
    listening: false,
  });
}
