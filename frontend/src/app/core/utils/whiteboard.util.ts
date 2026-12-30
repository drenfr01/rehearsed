import {
  FreehandStroke,
  WhiteboardConflictDetail,
  WhiteboardElement,
} from '@core/models/whiteboard.model';
import { getAgentColorHex } from '@core/utils/agent-display-colors.util';

export const WHITEBOARD_LOGICAL_WIDTH = 1200;
export const WHITEBOARD_LOGICAL_HEIGHT = 800;
export const SNAPSHOT_WIDTH = 768;
export const SNAPSHOT_HEIGHT = 512;
export const MAX_FREEHAND_STROKES = 50;
export const MAX_POINTS_PER_STROKE = 200;

export const PLANE_VIEWPORT = {
  x: 100,
  y: 60,
  width: 1000,
  height: 680,
  xMin: -10,
  xMax: 10,
  yMin: -7,
  yMax: 7,
} as const;

export function generateLocalElementId(prefix: 'group' | 'line'): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `el_t_${prefix}_${crypto.randomUUID().slice(0, 8)}`;
  }
  return `el_t_${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
}

interface Point2D {
  x: number;
  y: number;
}

function toPointPairs(points: readonly number[]): Point2D[] {
  const pairs: Point2D[] = [];
  const evenLen = points.length - (points.length % 2);
  for (let i = 0; i < evenLen; i += 2) {
    pairs.push({ x: points[i], y: points[i + 1] });
  }
  return pairs;
}

function perpendicularDistance(point: Point2D, start: Point2D, end: Point2D): number {
  const dx = end.x - start.x;
  const dy = end.y - start.y;
  if (dx === 0 && dy === 0) {
    return Math.hypot(point.x - start.x, point.y - start.y);
  }
  const num = Math.abs(dy * point.x - dx * point.y + end.x * start.y - end.y * start.x);
  return num / Math.hypot(dx, dy);
}

function rdpRecursive(pts: readonly Point2D[], epsilon: number): Point2D[] {
  if (pts.length <= 2) {
    return [...pts];
  }
  let maxDist = -1;
  let splitIdx = 0;
  const first = pts[0];
  const last = pts[pts.length - 1];
  for (let i = 1; i < pts.length - 1; i++) {
    const dist = perpendicularDistance(pts[i], first, last);
    if (dist > maxDist) {
      maxDist = dist;
      splitIdx = i;
    }
  }
  if (maxDist <= epsilon) {
    return [first, last];
  }
  const left = rdpRecursive(pts.slice(0, splitIdx + 1), epsilon);
  const right = rdpRecursive(pts.slice(splitIdx), epsilon);
  return [...left.slice(0, -1), ...right];
}

export function simplifyPolylineRdp(points: readonly number[], epsilon = 2.5): number[] {
  const pairs = toPointPairs(points);
  if (pairs.length <= 2) {
    return pairs.flatMap((p) => [Math.round(p.x * 10) / 10, Math.round(p.y * 10) / 10]);
  }
  const reduced = rdpRecursive(pairs, epsilon);
  return reduced.flatMap((p) => [Math.round(p.x * 10) / 10, Math.round(p.y * 10) / 10]);
}

function downsampleEvenPoints(points: number[]): number[] {
  const evenPoints = points.length % 2 === 1 ? points.slice(0, -1) : points;
  if (evenPoints.length <= MAX_POINTS_PER_STROKE) {
    return evenPoints;
  }
  const stride = Math.max(2, Math.ceil(evenPoints.length / MAX_POINTS_PER_STROKE) * 2);
  const sampled: number[] = [];
  for (let i = 0; i < evenPoints.length && sampled.length < MAX_POINTS_PER_STROKE; i += stride) {
    sampled.push(evenPoints[i], evenPoints[i + 1]);
  }
  return sampled;
}

export function capFreehandStrokes(strokes: readonly FreehandStroke[]): FreehandStroke[] {
  return strokes.slice(-MAX_FREEHAND_STROKES).map((stroke) => ({
    ...stroke,
    width: Math.max(1, Math.min(24, stroke.width ?? 3)),
    points: downsampleEvenPoints(simplifyPolylineRdp(stroke.points ?? [])),
  }));
}

export function isStudentElement(el: WhiteboardElement): boolean {
  return el.created_by !== 'teacher' && el.created_by !== 'task_seed';
}

export function resolveElementStrokeColor(
  el: WhiteboardElement,
  studentColors: ReadonlyMap<string, string>,
): string {
  const paramsColor = el.params?.color;
  if (paramsColor) {
    return getAgentColorHex(paramsColor, paramsColor);
  }
  if (!isStudentElement(el)) {
    return '#1e293b';
  }
  return getAgentColorHex(studentColors.get(el.created_by), '#0d9488');
}

export interface GroupBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

export function computeEqualGroupBox(index: number): GroupBox {
  const cols = 3;
  const width = 320;
  const height = 220;
  const gapX = 50;
  const gapY = 40;
  const startX = 70;
  const startY = 80;
  const col = index % cols;
  const row = Math.floor(index / cols);
  return {
    x: startX + col * (width + gapX),
    y: startY + row * (height + gapY),
    width,
    height,
  };
}

export function computeGroupItemCenters(
  box: GroupBox,
  itemCount: number,
  unequalSpacing: boolean,
): Array<{ x: number; y: number; r: number }> {
  const count = Math.max(1, Math.min(50, Math.round(itemCount)));
  const cols = Math.ceil(Math.sqrt(count * 1.4));
  const rows = Math.ceil(count / cols);
  const padX = 28;
  const padTop = 44;
  const padBottom = 20;
  const usableW = Math.max(40, box.width - padX * 2);
  const usableH = Math.max(40, box.height - padTop - padBottom);
  const cellW = usableW / cols;
  const cellH = usableH / rows;
  const r = Math.max(5, Math.min(16, Math.min(cellW, cellH) * 0.34));
  const items: Array<{ x: number; y: number; r: number }> = [];
  for (let i = 0; i < count; i++) {
    const col = i % cols;
    const row = Math.floor(i / cols);
    const jitterX = unequalSpacing ? ((i % 3) - 1) * Math.min(8, cellW * 0.22) : 0;
    const jitterY = unequalSpacing ? ((i % 2) * 2 - 1) * Math.min(6, cellH * 0.18) : 0;
    items.push({
      x: box.x + padX + cellW * (col + 0.5) + jitterX,
      y: box.y + padTop + cellH * (row + 0.5) + jitterY,
      r,
    });
  }
  return items;
}

function mathToCanvas(mx: number, my: number): [number, number] {
  const { x, y, width, height, xMin, xMax, yMin, yMax } = PLANE_VIEWPORT;
  const cx = x + ((mx - xMin) / (xMax - xMin)) * width;
  const cy = y + ((yMax - my) / (yMax - yMin)) * height;
  return [cx, cy];
}

function addUniquePoint(points: Point2D[], candidate: Point2D): void {
  const exists = points.some(
    (pt) => Math.abs(pt.x - candidate.x) < 1e-6 && Math.abs(pt.y - candidate.y) < 1e-6,
  );
  if (!exists) {
    points.push(candidate);
  }
}

export function computeLinearEquationSegment(
  slope: number,
  yIntercept: number,
): [number, number, number, number] | null {
  if (!Number.isFinite(slope) || !Number.isFinite(yIntercept)) {
    return null;
  }
  const { xMin, xMax, yMin, yMax } = PLANE_VIEWPORT;
  const candidates: Point2D[] = [];
  for (const x of [xMin, xMax]) {
    const y = slope * x + yIntercept;
    if (y >= yMin && y <= yMax) {
      addUniquePoint(candidates, { x, y });
    }
  }
  if (slope !== 0) {
    for (const y of [yMin, yMax]) {
      const x = (y - yIntercept) / slope;
      if (x >= xMin && x <= xMax) {
        addUniquePoint(candidates, { x, y });
      }
    }
  }
  if (candidates.length < 2) {
    return null;
  }
  const [x1, y1] = mathToCanvas(candidates[0].x, candidates[0].y);
  const [x2, y2] = mathToCanvas(candidates[1].x, candidates[1].y);
  return [x1, y1, x2, y2];
}

export function isWhiteboardConflictDetail(value: unknown): value is WhiteboardConflictDetail {
  if (!value || typeof value !== 'object') {
    return false;
  }
  const record = value as Record<string, unknown>;
  return (
    typeof record['board_version'] === 'number' &&
    Array.isArray(record['elements']) &&
    Array.isArray(record['freehand_strokes'])
  );
}
