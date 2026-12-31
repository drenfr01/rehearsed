import {
  CapturedSnapshot,
  FreehandStroke,
  WhiteboardElement,
  WhiteboardSnapshotMimeType,
} from '@core/models/whiteboard.model';
import {
  GroupBox,
  PLANE_VIEWPORT,
  SNAPSHOT_HEIGHT,
  SNAPSHOT_WIDTH,
  WHITEBOARD_LOGICAL_HEIGHT,
  WHITEBOARD_LOGICAL_WIDTH,
  computeArrayGridCells,
  computeEqualGroupBox,
  computeGroupItemCenters,
  computeLinearEquationSegment,
  computeNumberLineLayout,
  formatBoardNumber,
  isStudentElement,
  resolveElementStrokeColor,
} from '@core/utils/whiteboard.util';
import Konva from 'konva';
import rough from 'roughjs';
import { buildSketchCanvasImage } from './whiteboard-sketch-renderer.util';

export interface SceneRenderOptions {
  elementsLayer: Konva.Layer;
  inkLayer: Konva.Layer;
  elements: readonly WhiteboardElement[];
  freehandStrokes: readonly FreehandStroke[];
  focusedElementId: string | null;
  studentColors: ReadonlyMap<string, string>;
  isErasing: boolean;
  stageScale: number;
  onElementClick: (elementId: string) => void;
  onStrokeClick: (strokeId: string) => void;
}

const MIN_HIT_STROKE_CSS_PX = 24;
const MIN_HIT_STROKE_LOGICAL_PX = 16;
const DEFAULT_WEBP_QUALITY = 0.78;
const DEFAULT_JPEG_QUALITY = 0.85;
const DEFAULT_SKETCH_ROUGHNESS = 1.5;
const MESSY_SKETCH_ROUGHNESS = 2.1;

function hasImperfection(el: WhiteboardElement, flag: string): boolean {
  return (el.imperfections ?? []).includes(flag as never);
}

function buildCardBodyText(
  box: GroupBox,
  text: string,
  fontSize: number,
  fill: string,
): Konva.Text {
  return new Konva.Text({
    x: box.x + 16,
    y: box.y + 46,
    width: box.width - 32,
    height: box.height - 62,
    text,
    fontSize,
    fill,
    wrap: 'word',
    listening: false,
  });
}

function computeHitStrokeWidth(stageScale: number): number {
  const safeScale = stageScale > 0 ? stageScale : 1;
  return Math.max(MIN_HIT_STROKE_LOGICAL_PX, Math.round(MIN_HIT_STROKE_CSS_PX / safeScale));
}

function encodeCanvasSnapshot(
  canvas: HTMLCanvasElement,
  preferredMimeType: WhiteboardSnapshotMimeType,
): { dataUrl: string; mimeType: WhiteboardSnapshotMimeType } {
  let mimeType: WhiteboardSnapshotMimeType = preferredMimeType;
  let dataUrl =
    preferredMimeType === 'image/jpeg'
      ? canvas.toDataURL('image/jpeg', DEFAULT_JPEG_QUALITY)
      : preferredMimeType === 'image/png'
        ? canvas.toDataURL('image/png')
        : canvas.toDataURL('image/webp', DEFAULT_WEBP_QUALITY);
  if (!dataUrl.startsWith(`data:${mimeType}`)) {
    dataUrl = canvas.toDataURL('image/jpeg', DEFAULT_JPEG_QUALITY);
    mimeType = 'image/jpeg';
  }
  return { dataUrl, mimeType };
}

export function captureStageSnapshot(
  stage: Konva.Stage | null,
  preferredMimeType: WhiteboardSnapshotMimeType = 'image/webp',
): CapturedSnapshot | null {
  if (!stage) {
    return null;
  }
  try {
    const scale = stage.scaleX() || 1;
    const source = stage.toCanvas({
      pixelRatio: 1 / scale,
      width: stage.width(),
      height: stage.height(),
    });
    const offscreen = document.createElement('canvas');
    offscreen.width = SNAPSHOT_WIDTH;
    offscreen.height = SNAPSHOT_HEIGHT;
    const ctx = offscreen.getContext('2d');
    if (!ctx) return null;
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, SNAPSHOT_WIDTH, SNAPSHOT_HEIGHT);
    ctx.drawImage(source, 0, 0, SNAPSHOT_WIDTH, SNAPSHOT_HEIGHT);

    const { dataUrl, mimeType } = encodeCanvasSnapshot(offscreen, preferredMimeType);
    const commaIdx = dataUrl.indexOf(',');
    return commaIdx >= 0 ? { base64: dataUrl.slice(commaIdx + 1), mimeType } : null;
  } catch {
    return null;
  }
}

export function renderWhiteboardBackground(
  bgLayer: Konva.Layer,
  imageUrl: string | null,
  isCurrentRender: () => boolean,
): void {
  bgLayer.destroyChildren();
  bgLayer.add(
    new Konva.Rect({
      x: 0,
      y: 0,
      width: WHITEBOARD_LOGICAL_WIDTH,
      height: WHITEBOARD_LOGICAL_HEIGHT,
      fill: '#ffffff',
    }),
  );

  if (imageUrl) {
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
      if (!isCurrentRender()) return;
      bgLayer.add(
        new Konva.Image({
          image: img,
          x: 0,
          y: 0,
          width: WHITEBOARD_LOGICAL_WIDTH,
          height: WHITEBOARD_LOGICAL_HEIGHT,
          opacity: 0.9,
        }),
      );
      bgLayer.batchDraw();
    };
    img.src = imageUrl;
  }
  bgLayer.batchDraw();
}

function renderCoordinateAxes(layer: Konva.Layer): void {
  const { x, y, width, height, xMin, xMax, yMin, yMax } = PLANE_VIEWPORT;
  const gridGroup = new Konva.Group({ listening: false });
  const zeroX = x + ((0 - xMin) / (xMax - xMin)) * width;
  const zeroY = y + ((yMax - 0) / (yMax - yMin)) * height;

  gridGroup.add(
    new Konva.Rect({ x, y, width, height, stroke: '#cbd5e1', strokeWidth: 1.5, fill: '#f8fafc' }),
    new Konva.Line({ points: [x, zeroY, x + width, zeroY], stroke: '#334155', strokeWidth: 2 }),
    new Konva.Line({ points: [zeroX, y, zeroX, y + height], stroke: '#334155', strokeWidth: 2 }),
  );
  layer.add(gridGroup);
}

function buildRoughGroupImage(
  box: GroupBox,
  el: WhiteboardElement,
  color: string,
  unequal: boolean,
): Konva.Image {
  const { width, height } = box;
  const offscreen = document.createElement('canvas');
  offscreen.width = width;
  offscreen.height = height;
  const rc = rough.canvas(offscreen);
  rc.rectangle(4, 4, width - 8, height - 8, {
    stroke: color,
    strokeWidth: 2.5,
    roughness: 1.8,
  });
  for (const dot of computeGroupItemCenters(
    { x: 0, y: 0, width, height },
    el.params?.item_count ?? 0,
    unequal,
  )) {
    rc.circle(dot.x, dot.y, dot.r * 2, {
      stroke: color,
      fill: color,
      fillStyle: 'hachure',
      roughness: 1.6,
    });
  }
  return new Konva.Image({ image: offscreen, x: box.x, y: box.y, width, height });
}

function addBoxDecorations(
  group: Konva.Group,
  box: GroupBox,
  el: WhiteboardElement,
  color: string,
  focused: boolean,
): void {
  const imperfections = el.imperfections ?? [];
  if (focused || el.params?.highlighted) {
    group.add(
      new Konva.Rect({
        x: box.x - 4,
        y: box.y - 4,
        width: box.width + 8,
        height: box.height + 8,
        stroke: '#f59e0b',
        strokeWidth: 3,
        dash: [8, 6],
        cornerRadius: 14,
        listening: false,
      }),
    );
  }
  if (!imperfections.includes('missing_labels') && el.params?.label) {
    group.add(
      new Konva.Text({
        x: box.x + 12,
        y: box.y + 10,
        text: el.params.label,
        fontSize: 18,
        fontStyle: 'bold',
        fill: color,
        listening: false,
      }),
    );
  }
  if (imperfections.includes('crossed_out')) {
    group.add(
      new Konva.Line({
        points: [box.x + 10, box.y + 10, box.x + box.width - 10, box.y + box.height - 10],
        stroke: '#ef4444',
        strokeWidth: 3,
        listening: false,
      }),
    );
  }
}

function buildRoughBoxFrame(box: GroupBox, color: string): Konva.Image {
  const offscreen = document.createElement('canvas');
  offscreen.width = box.width;
  offscreen.height = box.height;
  rough.canvas(offscreen).rectangle(4, 4, box.width - 8, box.height - 8, {
    stroke: color,
    strokeWidth: 2.5,
    roughness: 1.8,
  });
  return new Konva.Image({
    image: offscreen,
    x: box.x,
    y: box.y,
    width: box.width,
    height: box.height,
  });
}

function addCardFrame(
  group: Konva.Group,
  box: GroupBox,
  el: WhiteboardElement,
  color: string,
  focused: boolean,
  fill = '#f8fafc',
): void {
  if (isStudentElement(el)) {
    group.add(buildRoughBoxFrame(box, color));
    return;
  }
  group.add(
    new Konva.Rect({
      x: box.x,
      y: box.y,
      width: box.width,
      height: box.height,
      stroke: color,
      strokeWidth: focused ? 4 : 2.5,
      cornerRadius: 12,
      fill: focused ? 'rgba(245, 158, 11, 0.08)' : fill,
    }),
  );
}

interface CardRenderContext {
  layer: Konva.Layer;
  el: WhiteboardElement;
  box: GroupBox;
  color: string;
  focused: boolean;
  onClick: (elementId: string) => void;
}

function finalizeCard(ctx: CardRenderContext, group: Konva.Group): void {
  addBoxDecorations(group, ctx.box, ctx.el, ctx.color, ctx.focused);
  group.on('pointerclick', () => ctx.onClick(ctx.el.id));
  ctx.layer.add(group);
}

function renderEqualGroup(ctx: CardRenderContext): void {
  const unequal = hasImperfection(ctx.el, 'unequal_spacing');
  const group = new Konva.Group({ id: ctx.el.id });
  if (isStudentElement(ctx.el)) {
    group.add(buildRoughGroupImage(ctx.box, ctx.el, ctx.color, unequal));
  } else {
    addCardFrame(group, ctx.box, ctx.el, ctx.color, ctx.focused);
    for (const dot of computeGroupItemCenters(ctx.box, ctx.el.params?.item_count ?? 0, unequal)) {
      group.add(new Konva.Circle({ x: dot.x, y: dot.y, radius: dot.r, fill: ctx.color }));
    }
  }
  finalizeCard(ctx, group);
}

function renderBoxPrimitive(ctx: CardRenderContext): void {
  const group = new Konva.Group({ id: ctx.el.id });
  addCardFrame(group, ctx.box, ctx.el, ctx.color, ctx.focused, '#ffffff');
  finalizeCard(ctx, group);
}

function renderTextNote(ctx: CardRenderContext): void {
  const group = new Konva.Group({ id: ctx.el.id });
  addCardFrame(group, ctx.box, ctx.el, ctx.color, ctx.focused, '#fefce8');
  group.add(buildCardBodyText(ctx.box, ctx.el.params?.text ?? '', 20, '#0f172a'));
  finalizeCard(ctx, group);
}

function renderArrayPrimitive(ctx: CardRenderContext): void {
  const group = new Konva.Group({ id: ctx.el.id });
  addCardFrame(group, ctx.box, ctx.el, ctx.color, ctx.focused, '#ffffff');
  const cells = computeArrayGridCells(ctx.box, ctx.el.params?.rows ?? 1, ctx.el.params?.cols ?? 1);
  for (const cell of cells) {
    group.add(
      new Konva.Rect({
        x: cell.x,
        y: cell.y,
        width: cell.width,
        height: cell.height,
        stroke: ctx.color,
        strokeWidth: 1.5,
        fill: 'rgba(13, 148, 136, 0.08)',
        listening: false,
      }),
    );
  }
  finalizeCard(ctx, group);
}

function renderNumberLinePrimitive(ctx: CardRenderContext): void {
  const group = new Konva.Group({ id: ctx.el.id });
  addCardFrame(group, ctx.box, ctx.el, ctx.color, ctx.focused, '#ffffff');
  const layout = computeNumberLineLayout(
    ctx.box,
    ctx.el.params?.min_value ?? 0,
    ctx.el.params?.max_value ?? 10,
    ctx.el.params?.marked_values ?? [],
  );
  if (layout) {
    group.add(
      new Konva.Arrow({
        points: [layout.startX, layout.lineY, layout.endX, layout.lineY],
        stroke: ctx.color,
        fill: ctx.color,
        strokeWidth: 2.5,
        pointerLength: 8,
        pointerWidth: 8,
        pointerAtBeginning: true,
        listening: false,
      }),
    );
    for (const tick of layout.ticks) {
      group.add(
        new Konva.Line({
          points: [tick.x, layout.lineY - 8, tick.x, layout.lineY + 8],
          stroke: ctx.color,
          strokeWidth: 2,
          listening: false,
        }),
        new Konva.Text({
          x: tick.x - 20,
          y: layout.lineY + 12,
          width: 40,
          align: 'center',
          text: formatBoardNumber(tick.value),
          fontSize: 12,
          fill: '#334155',
          listening: false,
        }),
      );
    }
    for (const mark of layout.marks) {
      group.add(
        new Konva.Circle({
          x: mark.x,
          y: layout.lineY,
          radius: 7,
          fill: ctx.color,
          listening: false,
        }),
        new Konva.Text({
          x: mark.x - 22,
          y: layout.lineY - 28,
          width: 44,
          align: 'center',
          text: formatBoardNumber(mark.value),
          fontSize: 13,
          fontStyle: 'bold',
          fill: ctx.color,
          listening: false,
        }),
      );
    }
  }
  finalizeCard(ctx, group);
}

function renderLinearEquation(
  layer: Konva.Layer,
  el: WhiteboardElement,
  color: string,
  focused: boolean,
  hitStrokeWidth: number,
  onClick: (elementId: string) => void,
): void {
  const segment = computeLinearEquationSegment(el.params?.slope ?? 1, el.params?.y_intercept ?? 0);
  if (!segment) return;
  const group = new Konva.Group({ id: el.id });
  group.add(
    new Konva.Line({
      points: segment,
      stroke: focused ? '#f59e0b' : color,
      strokeWidth: focused ? 5 : 3.5,
      dash: isStudentElement(el) ? [10, 4] : undefined,
      hitStrokeWidth,
    }),
  );
  if (el.params?.label) {
    group.add(
      new Konva.Text({
        x: Math.min(segment[2] - 80, WHITEBOARD_LOGICAL_WIDTH - 220),
        y: Math.max(24, segment[3] - 26),
        text: el.params.label,
        fontSize: 16,
        fontStyle: 'bold',
        fill: color,
        listening: false,
      }),
    );
  }
  group.on('pointerclick', () => onClick(el.id));
  layer.add(group);
}

function renderSketchPrimitive(ctx: CardRenderContext): void {
  const group = new Konva.Group({ id: ctx.el.id });
  addCardFrame(group, ctx.box, ctx.el, ctx.color, ctx.focused, '#ffffff');
  const shapes = ctx.el.params?.shapes ?? [];
  if (shapes.length > 0) {
    const roughness = hasImperfection(ctx.el, 'unequal_spacing')
      ? MESSY_SKETCH_ROUGHNESS
      : DEFAULT_SKETCH_ROUGHNESS;
    group.add(buildSketchCanvasImage(ctx.box, shapes, ctx.color, roughness));
  } else if (ctx.el.params?.intent) {
    group.add(buildCardBodyText(ctx.box, ctx.el.params.intent, 16, '#475569'));
  }
  finalizeCard(ctx, group);
}

const CARD_RENDERERS: Record<string, (ctx: CardRenderContext) => void> = {
  equal_groups: renderEqualGroup,
  box: renderBoxPrimitive,
  text_note: renderTextNote,
  array: renderArrayPrimitive,
  number_line: renderNumberLinePrimitive,
  sketch: renderSketchPrimitive,
};

export function renderWhiteboardScene(options: SceneRenderOptions): void {
  const { elementsLayer, inkLayer, elements, freehandStrokes, focusedElementId, studentColors } =
    options;
  elementsLayer.destroyChildren();
  inkLayer.destroyChildren();

  if (elements.some((el) => el.kind === 'coordinate_plane')) {
    renderCoordinateAxes(elementsLayer);
  }

  const hitStrokeWidth = computeHitStrokeWidth(options.stageScale);

  let cardIndex = 0;
  for (const el of elements) {
    const color = resolveElementStrokeColor(el, studentColors);
    const focused = focusedElementId === el.id;
    const cardRenderer = CARD_RENDERERS[el.kind];
    if (cardRenderer) {
      cardRenderer({
        layer: elementsLayer,
        el,
        box: computeEqualGroupBox(cardIndex++),
        color,
        focused,
        onClick: options.onElementClick,
      });
    } else {
      renderLinearEquation(
        elementsLayer,
        el,
        color,
        focused,
        hitStrokeWidth,
        options.onElementClick,
      );
    }
  }

  for (const stroke of freehandStrokes) {
    const line = new Konva.Line({
      id: stroke.id,
      points: stroke.points ?? [],
      stroke: stroke.color ?? '#1e293b',
      strokeWidth: stroke.width ?? 3,
      lineCap: 'round',
      lineJoin: 'round',
      tension: 0.3,
      hitStrokeWidth,
      listening: options.isErasing,
    });
    if (options.isErasing) {
      line.on('pointerclick', () => options.onStrokeClick(stroke.id));
    }
    inkLayer.add(line);
  }

  elementsLayer.batchDraw();
  inkLayer.batchDraw();
}
