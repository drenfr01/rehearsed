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
import { MatIconModule } from '@angular/material/icon';
import {
  CapturedSnapshot,
  FreehandStroke,
  WhiteboardCommand,
  WhiteboardElement,
  WhiteboardTool,
  WhiteboardViewState,
} from '@core/models/whiteboard.model';
import {
  WHITEBOARD_LOGICAL_HEIGHT,
  WHITEBOARD_LOGICAL_WIDTH,
  simplifyPolylineRdp,
} from '@core/utils/whiteboard.util';
import {
  captureStageSnapshot,
  renderWhiteboardBackground,
  renderWhiteboardScene,
} from '@shared/whiteboard/whiteboard-renderer.util';
import {
  PEN_COLORS,
  WhiteboardToolbarComponent,
} from '@shared/whiteboard/whiteboard-toolbar/whiteboard-toolbar.component';
import Konva from 'konva';

const DEFAULT_VIEW_STATE: WhiteboardViewState = {
  boardVersion: 0,
  narratedBoard: '',
  canUndo: false,
  canRedo: false,
  conflictNotice: '',
};

@Component({
  selector: 'app-whiteboard',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [MatIconModule, WhiteboardToolbarComponent],
  templateUrl: './whiteboard.component.html',
  styleUrl: './whiteboard.component.css',
})
export class WhiteboardComponent {
  private readonly destroyRef = inject(DestroyRef);
  private readonly stageHost = viewChild.required<ElementRef<HTMLDivElement>>('stageHost');
  private readonly toolbarRef = viewChild(WhiteboardToolbarComponent);

  readonly viewState = input<WhiteboardViewState>(DEFAULT_VIEW_STATE);
  readonly elements = input<WhiteboardElement[]>([]);
  readonly freehandStrokes = input<FreehandStroke[]>([]);
  readonly focusedElementId = input<string | null>(null);
  readonly disabled = input<boolean>(false);
  readonly studentColors = input<ReadonlyMap<string, string>>(new Map());
  readonly backgroundImageUrl = input<string | null>(null);

  readonly action = output<WhiteboardCommand>();

  protected readonly activeTool = signal<WhiteboardTool>('pen');
  protected readonly activePenColor = signal<string>(PEN_COLORS[0].hex);

  protected readonly statusSummary = computed(
    () => this.viewState().narratedBoard || 'Whiteboard is ready for drawings and math stamps.',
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

  protected onToolbarAction(command: WhiteboardCommand): void {
    this.action.emit(command);
  }

  protected onKeyboardElementAction(elementId: string): void {
    if (this.disabled()) return;
    if (this.activeTool() === 'pen') {
      this.action.emit({ type: 'pinElement', elementId });
      return;
    }
    this.handleElementClick(elementId);
  }

  captureSnapshot(): CapturedSnapshot | null {
    return captureStageSnapshot(this.stage);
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
    const width = host.clientWidth > 0 ? host.clientWidth : WHITEBOARD_LOGICAL_WIDTH;
    const scale = width / WHITEBOARD_LOGICAL_WIDTH;
    this.stage.width(width);
    this.stage.height(Math.round(WHITEBOARD_LOGICAL_HEIGHT * scale));
    this.stage.scale({ x: scale, y: scale });
    this.stage.batchDraw();
  }

  private renderBackground(): void {
    if (!this.bgLayer) return;
    const seq = ++this.bgRenderSeq;
    renderWhiteboardBackground(
      this.bgLayer,
      this.backgroundImageUrl(),
      () => !!this.bgLayer && seq === this.bgRenderSeq,
    );
  }

  private renderScene(): void {
    if (!this.elementsLayer || !this.inkLayer) return;
    renderWhiteboardScene({
      elementsLayer: this.elementsLayer,
      inkLayer: this.inkLayer,
      elements: this.elements(),
      freehandStrokes: this.freehandStrokes(),
      focusedElementId: this.focusedElementId(),
      studentColors: this.studentColors(),
      onElementClick: (elementId) => this.handleElementClick(elementId),
      onStrokeClick: (strokeId) => {
        if (!this.disabled() && this.activeTool() === 'eraser') {
          this.action.emit({ type: 'eraseStroke', strokeId });
        }
      },
    });
  }

  private handleElementClick(elementId: string): void {
    if (this.disabled()) return;
    const tool = this.activeTool();
    if (tool === 'pin') {
      this.action.emit({ type: 'pinElement', elementId });
    } else if (tool === 'eraser') {
      this.action.emit({ type: 'eraseElement', elementId });
    } else if (tool === 'label') {
      const text = this.toolbarRef()?.labelText() ?? '';
      if (text) {
        this.action.emit({ type: 'labelElement', elementId, label: text });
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
    this.action.emit({
      type: 'addStroke',
      stroke: {
        id: `stroke_${Date.now()}_${++this.strokeSeq}`,
        color: this.activePenColor(),
        width: 3.5,
        points: simplifyPolylineRdp(rawPoints),
      },
    });
  }
}
