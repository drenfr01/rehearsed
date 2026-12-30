import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import Konva from 'konva';
import rough from 'roughjs';
import {
  CapturedSnapshot,
  FreehandStroke,
  WhiteboardElement,
  WhiteboardTool,
} from '../../core/models/whiteboard.model';
import {
  PLANE_VIEWPORT,
  SNAPSHOT_HEIGHT,
  SNAPSHOT_WIDTH,
  WHITEBOARD_LOGICAL_HEIGHT,
  WHITEBOARD_LOGICAL_WIDTH,
  computeEqualGroupBox,
  computeGroupItemCenters,
  computeLinearEquationSegment,
  isStudentElement,
  resolveElementStrokeColor,
  simplifyPolylineRdp,
} from '../../core/utils/whiteboard.util';

const PEN_COLORS = ['#1e293b', '#0d9488', '#e11d48'] as const;

@Component({
  selector: 'app-whiteboard',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [MatButtonModule, MatIconModule, MatTooltipModule],
  templateUrl: './whiteboard.component.html',
  styleUrl: './whiteboard.component.css',
})
export class WhiteboardComponent {
  private readonly destroyRef = inject(DestroyRef);
  private readonly stageHost = viewChild.required<ElementRef<HTMLDivElement>>('stageHost');

  readonly elements = input<WhiteboardElement[]>([]);
  readonly freehandStrokes = input<FreehandStroke[]>([]);
  readonly focusedElementId = input<string | null>(null);
  readonly narratedBoard = input<string>('');
  readonly boardVersion = input<number>(0);
  readonly canUndo = input<boolean>(false);
  readonly canRedo = input<boolean>(false);
  readonly disabled = input<boolean>(false);
  readonly conflictNotice = input<string>('');
  readonly studentColors = input<ReadonlyMap<string, string>>(new Map());
  readonly backgroundImageUrl = input<string | null>(null);

  readonly strokeAdded = output<FreehandStroke>();
  readonly stampGroup = output<{ itemCount: number; label: string }>();
  readonly stampLine = output<{ slope: number; yIntercept: number; label: string }>();
  readonly elementPinned = output<string | null>();
  readonly elementLabeled = output<{ elementId: string; label: string }>();
  readonly elementErased = output<string>();
  readonly strokeErased = output<string>();
  readonly boardCleared = output<void>();
  readonly undoRequested = output<void>();
  readonly redoRequested = output<void>();

  protected readonly penColors = PEN_COLORS;
  protected readonly activeTool = signal<WhiteboardTool>('pen');
  protected readonly activePenColor = signal<string>(PEN_COLORS[0]);
  protected readonly labelDraft = signal<string>('');
  protected readonly groupCountDraft = signal<number>(3);
  protected readonly slopeDraft = signal<number>(1);
  protected readonly interceptDraft = signal<number>(0);

  protected readonly statusSummary = computed(
    () => this.narratedBoard() || 'Whiteboard is ready for drawings and math stamps.',
  );

  private stage: Konva.Stage | null = null;
  private bgLayer: Konva.Layer | null = null;
  private elementsLayer: Konva.Layer | null = null;
  private inkLayer: Konva.Layer | null = null;
  private activeStrokeLine: Konva.Line | null = null;
  private activeStrokePoints: number[] = [];
  private isDrawing = false;
  private resizeObserver: ResizeObserver | null = null;
  private strokeSeq = 0;
  private bgRenderSeq = 0;

  constructor() {
    afterNextRender(() => {
      this.initializeStage();
      this.renderBackground();
      this.renderScene();
    });

    effect(() => {
      this.elements();
      this.freehandStrokes();
      this.focusedElementId();
      this.studentColors();
      if (this.stage) {
        this.renderScene();
      }
    });

    effect(() => {
      this.backgroundImageUrl();
      if (this.stage) {
        this.renderBackground();
      }
    });

    this.destroyRef.onDestroy(() => {
      this.bgRenderSeq++;
      this.resizeObserver?.disconnect();
      this.resizeObserver = null;
      this.stage?.destroy();
      this.stage = null;
      this.bgLayer = null;
      this.elementsLayer = null;
      this.inkLayer = null;
    });
  }

  protected selectTool(tool: WhiteboardTool): void {
    this.activeTool.set(tool);
  }

  protected selectPenColor(color: string): void {
    this.activePenColor.set(color);
    this.activeTool.set('pen');
  }

  protected onLabelInput(event: Event): void {
    this.labelDraft.set((event.target as HTMLInputElement).value);
  }

  protected onGroupCountInput(event: Event): void {
    const val = Number((event.target as HTMLInputElement).value);
    this.groupCountDraft.set(Number.isFinite(val) ? Math.max(1, Math.min(50, Math.round(val))) : 3);
  }

  protected onSlopeInput(event: Event): void {
    const val = Number((event.target as HTMLInputElement).value);
    this.slopeDraft.set(Number.isFinite(val) ? val : 0);
  }

  protected onInterceptInput(event: Event): void {
    const val = Number((event.target as HTMLInputElement).value);
    this.interceptDraft.set(Number.isFinite(val) ? val : 0);
  }

  protected onStampGroup(): void {
    this.stampGroup.emit({
      itemCount: this.groupCountDraft(),
      label: this.labelDraft().trim(),
    });
  }

  protected onStampLine(): void {
    this.stampLine.emit({
      slope: this.slopeDraft(),
      yIntercept: this.interceptDraft(),
      label: this.labelDraft().trim(),
    });
  }

  captureSnapshot(): CapturedSnapshot | null {
    if (!this.stage) {
      return null;
    }
    try {
      const scale = this.stage.scaleX() || 1;
      const source = this.stage.toCanvas({
        pixelRatio: 1 / scale,
        width: this.stage.width(),
        height: this.stage.height(),
      });
      const offscreen = document.createElement('canvas');
      offscreen.width = SNAPSHOT_WIDTH;
      offscreen.height = SNAPSHOT_HEIGHT;
      const ctx = offscreen.getContext('2d');
      if (!ctx) return null;
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, SNAPSHOT_WIDTH, SNAPSHOT_HEIGHT);
      ctx.drawImage(source, 0, 0, SNAPSHOT_WIDTH, SNAPSHOT_HEIGHT);

      let dataUrl = offscreen.toDataURL('image/webp', 0.78);
      let mimeType = 'image/webp';
      if (!dataUrl.startsWith('data:image/webp')) {
        dataUrl = offscreen.toDataURL('image/jpeg', 0.8);
        mimeType = 'image/jpeg';
      }
      const commaIdx = dataUrl.indexOf(',');
      return commaIdx >= 0 ? { base64: dataUrl.slice(commaIdx + 1), mimeType } : null;
    } catch {
      return null;
    }
  }

  private initializeStage(): void {
    const host = this.stageHost().nativeElement;
    this.stage = new Konva.Stage({
      container: host,
      width: WHITEBOARD_LOGICAL_WIDTH,
      height: WHITEBOARD_LOGICAL_HEIGHT,
    });
    this.bgLayer = new Konva.Layer({ listening: false });
    this.elementsLayer = new Konva.Layer();
    this.inkLayer = new Konva.Layer();
    this.stage.add(this.bgLayer, this.elementsLayer, this.inkLayer);

    this.stage.on('pointerdown', () => this.handlePointerDown());
    this.stage.on('pointermove', () => this.handlePointerMove());
    this.stage.on('pointerup pointerleave', () => this.handlePointerUp());

    this.fitStageToHost();
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => this.fitStageToHost());
      this.resizeObserver.observe(host);
    }
  }

  private fitStageToHost(): void {
    if (!this.stage) return;
    const host = this.stageHost().nativeElement;
    const width = Math.max(320, host.clientWidth || WHITEBOARD_LOGICAL_WIDTH);
    const scale = width / WHITEBOARD_LOGICAL_WIDTH;
    this.stage.width(width);
    this.stage.height(Math.round(WHITEBOARD_LOGICAL_HEIGHT * scale));
    this.stage.scale({ x: scale, y: scale });
    this.stage.batchDraw();
  }

  private renderBackground(): void {
    if (!this.bgLayer) return;
    this.bgLayer.destroyChildren();
    this.bgLayer.add(
      new Konva.Rect({
        x: 0,
        y: 0,
        width: WHITEBOARD_LOGICAL_WIDTH,
        height: WHITEBOARD_LOGICAL_HEIGHT,
        fill: '#ffffff',
      }),
    );

    const seq = ++this.bgRenderSeq;
    const url = this.backgroundImageUrl();
    if (url) {
      const img = new Image();
      img.crossOrigin = 'anonymous';
      img.onload = () => {
        if (!this.bgLayer || seq !== this.bgRenderSeq) return;
        this.bgLayer.add(
          new Konva.Image({
            image: img,
            x: 0,
            y: 0,
            width: WHITEBOARD_LOGICAL_WIDTH,
            height: WHITEBOARD_LOGICAL_HEIGHT,
            opacity: 0.9,
          }),
        );
        this.bgLayer.batchDraw();
      };
      img.src = url;
    }
    this.bgLayer.batchDraw();
  }

  private renderScene(): void {
    if (!this.elementsLayer || !this.inkLayer) return;
    this.elementsLayer.destroyChildren();
    this.inkLayer.destroyChildren();

    const els = this.elements();
    if (els.some((el) => el.kind === 'coordinate_plane')) {
      this.renderCoordinateAxes(this.elementsLayer);
    }

    let groupIndex = 0;
    for (const el of els) {
      const color = resolveElementStrokeColor(el, this.studentColors());
      const focused = this.focusedElementId() === el.id;
      if (el.kind === 'equal_groups') {
        this.renderEqualGroup(this.elementsLayer, el, groupIndex++, color, focused);
      } else {
        this.renderLinearEquation(this.elementsLayer, el, color, focused);
      }
    }

    for (const stroke of this.freehandStrokes()) {
      const line = new Konva.Line({
        id: stroke.id,
        points: stroke.points,
        stroke: stroke.color,
        strokeWidth: stroke.width,
        lineCap: 'round',
        lineJoin: 'round',
        tension: 0.3,
        hitStrokeWidth: 16,
      });
      line.on('pointerclick', () => {
        if (!this.disabled() && this.activeTool() === 'eraser') {
          this.strokeErased.emit(stroke.id);
        }
      });
      this.inkLayer.add(line);
    }

    this.elementsLayer.batchDraw();
    this.inkLayer.batchDraw();
  }

  private renderCoordinateAxes(layer: Konva.Layer): void {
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

  private renderEqualGroup(
    layer: Konva.Layer,
    el: WhiteboardElement,
    index: number,
    color: string,
    focused: boolean,
  ): void {
    const box = computeEqualGroupBox(index);
    const imperfections = el.imperfections ?? [];
    const unequal = imperfections.includes('unequal_spacing');
    const missingLabels = imperfections.includes('missing_labels');
    const crossedOut = imperfections.includes('crossed_out');
    const group = new Konva.Group({ id: el.id });

    if (isStudentElement(el)) {
      group.add(this.buildRoughGroupImage(box, el, color, unequal));
    } else {
      group.add(
        new Konva.Rect({
          x: box.x,
          y: box.y,
          width: box.width,
          height: box.height,
          stroke: color,
          strokeWidth: focused ? 4 : 2.5,
          cornerRadius: 12,
          fill: focused ? 'rgba(245, 158, 11, 0.08)' : '#f8fafc',
        }),
      );
      for (const dot of computeGroupItemCenters(box, el.params.item_count ?? 1, unequal)) {
        group.add(new Konva.Circle({ x: dot.x, y: dot.y, radius: dot.r, fill: color }));
      }
    }

    if (focused || el.params.highlighted) {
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

    if (!missingLabels && el.params.label) {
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

    if (crossedOut) {
      group.add(
        new Konva.Line({
          points: [box.x + 10, box.y + 10, box.x + box.width - 10, box.y + box.height - 10],
          stroke: '#ef4444',
          strokeWidth: 3,
          listening: false,
        }),
      );
    }

    group.on('pointerclick', () => this.handleElementClick(el.id));
    layer.add(group);
  }

  private buildRoughGroupImage(
    box: { x: number; y: number; width: number; height: number },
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
      el.params.item_count ?? 1,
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

  private renderLinearEquation(
    layer: Konva.Layer,
    el: WhiteboardElement,
    color: string,
    focused: boolean,
  ): void {
    const segment = computeLinearEquationSegment(el.params.slope ?? 1, el.params.y_intercept ?? 0);
    if (!segment) return;
    const group = new Konva.Group({ id: el.id });
    group.add(
      new Konva.Line({
        points: segment,
        stroke: focused ? '#f59e0b' : color,
        strokeWidth: focused ? 5 : 3.5,
        dash: isStudentElement(el) ? [10, 4] : undefined,
        hitStrokeWidth: 16,
      }),
    );
    if (el.params.label) {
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
    group.on('pointerclick', () => this.handleElementClick(el.id));
    layer.add(group);
  }

  private handleElementClick(elementId: string): void {
    if (this.disabled()) return;
    const tool = this.activeTool();
    if (tool === 'pin') {
      this.elementPinned.emit(elementId);
    } else if (tool === 'eraser') {
      this.elementErased.emit(elementId);
    } else if (tool === 'label') {
      const text = this.labelDraft().trim();
      if (text) {
        this.elementLabeled.emit({ elementId, label: text });
      }
    }
  }

  private getLogicalPointer(): { x: number; y: number } | null {
    if (!this.stage) return null;
    const pointer = this.stage.getPointerPosition();
    if (!pointer) return null;
    const scale = this.stage.scaleX() || 1;
    return { x: pointer.x / scale, y: pointer.y / scale };
  }

  private handlePointerDown(): void {
    if (this.disabled() || this.activeTool() !== 'pen' || !this.inkLayer) return;
    const pt = this.getLogicalPointer();
    if (!pt) return;
    this.isDrawing = true;
    this.activeStrokePoints = [pt.x, pt.y];
    this.activeStrokeLine = new Konva.Line({
      points: this.activeStrokePoints,
      stroke: this.activePenColor(),
      strokeWidth: 3.5,
      lineCap: 'round',
      lineJoin: 'round',
      listening: false,
    });
    this.inkLayer.add(this.activeStrokeLine);
  }

  private handlePointerMove(): void {
    if (!this.isDrawing || !this.activeStrokeLine || !this.inkLayer) return;
    const pt = this.getLogicalPointer();
    if (!pt) return;
    this.activeStrokePoints.push(pt.x, pt.y);
    this.activeStrokeLine.points(this.activeStrokePoints);
    this.inkLayer.batchDraw();
  }

  private handlePointerUp(): void {
    if (!this.isDrawing) return;
    this.isDrawing = false;
    const rawPoints = [...this.activeStrokePoints];
    this.activeStrokeLine?.destroy();
    this.activeStrokeLine = null;
    this.activeStrokePoints = [];
    if (rawPoints.length < 4) return;
    this.strokeAdded.emit({
      id: `stroke_${Date.now()}_${++this.strokeSeq}`,
      color: this.activePenColor(),
      width: 3.5,
      points: simplifyPolylineRdp(rawPoints),
    });
  }
}
