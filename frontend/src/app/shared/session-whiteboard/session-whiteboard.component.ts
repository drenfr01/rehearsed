import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  output,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { CapturedSnapshot, FreehandStroke } from '@core/models/whiteboard.model';
import { WhiteboardService } from '@core/services/whiteboard.service';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { WhiteboardComponent } from '@shared/whiteboard/whiteboard.component';

export interface WhiteboardStudentColorSource {
  readonly id: string;
  readonly name: string;
  readonly display_text_color?: string | null;
}

@Component({
  selector: 'app-session-whiteboard',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [WhiteboardComponent],
  template: `
    <app-whiteboard
      [elements]="elements()"
      [freehandStrokes]="freehandStrokes()"
      [focusedElementId]="focusedElementId()"
      [narratedBoard]="narratedBoard()"
      [boardVersion]="boardVersion()"
      [canUndo]="canUndo()"
      [canRedo]="canRedo()"
      [disabled]="disabled()"
      [conflictNotice]="conflictNotice()"
      [studentColors]="studentColorMap()"
      (strokeAdded)="onStrokeAdded($event)"
      (stampGroup)="onStampGroup($event)"
      (stampLine)="onStampLine($event)"
      (elementPinned)="onElementPinned($event)"
      (elementLabeled)="onElementLabeled($event)"
      (elementErased)="onElementErased($event)"
      (strokeErased)="onStrokeErased($event)"
      (boardCleared)="onBoardCleared()"
      (undoRequested)="onUndo()"
      (redoRequested)="onRedo()"
    />
  `,
})
export class SessionWhiteboardComponent {
  private readonly destroyRef = inject(DestroyRef);
  private readonly whiteboardService = inject(WhiteboardService);
  private readonly whiteboardRef = viewChild(WhiteboardComponent);

  readonly runId = input<string | null>(null);
  readonly students = input<readonly WhiteboardStudentColorSource[]>([]);
  readonly disabled = input<boolean>(false);

  readonly boardMutated = output<void>();
  readonly loadFailed = output<string>();

  protected readonly elements = this.whiteboardService.elements;
  protected readonly freehandStrokes = this.whiteboardService.freehandStrokes;
  protected readonly focusedElementId = this.whiteboardService.focusedElementId;
  protected readonly narratedBoard = this.whiteboardService.narratedBoard;
  protected readonly boardVersion = this.whiteboardService.boardVersion;
  protected readonly canUndo = this.whiteboardService.canUndo;
  protected readonly canRedo = this.whiteboardService.canRedo;
  protected readonly conflictNotice = this.whiteboardService.conflictNotice;

  protected readonly studentColorMap = computed<ReadonlyMap<string, string>>(() => {
    const map = new Map<string, string>();
    for (const student of this.students()) {
      if (student.display_text_color) {
        map.set(student.id, student.display_text_color);
        map.set(student.name, student.display_text_color);
      }
    }
    return map;
  });

  private lastLoadedRunId: string | null = null;

  constructor() {
    effect(() => {
      const activeRunId = this.runId();
      if (!activeRunId) {
        this.lastLoadedRunId = null;
        return;
      }
      if (activeRunId === this.lastLoadedRunId) {
        return;
      }
      this.lastLoadedRunId = activeRunId;
      this.whiteboardService
        .loadState(activeRunId)
        .pipe(takeUntilDestroyed(this.destroyRef))
        .subscribe({
          error: (err: unknown) => {
            this.loadFailed.emit(
              extractHttpErrorMessage(err, 'Failed to restore whiteboard state.'),
            );
          },
        });
    });

    this.destroyRef.onDestroy(() => {
      this.whiteboardService.reset();
    });
  }

  captureSnapshot(): CapturedSnapshot | null {
    return this.whiteboardRef()?.captureSnapshot() ?? null;
  }

  protected onStrokeAdded(stroke: FreehandStroke): void {
    this.whiteboardService.addFreehandStroke(stroke);
    this.boardMutated.emit();
  }

  protected onStampGroup(evt: { itemCount: number; label: string }): void {
    this.whiteboardService.stampEqualGroup(evt.itemCount, evt.label);
    this.boardMutated.emit();
  }

  protected onStampLine(evt: { slope: number; yIntercept: number; label: string }): void {
    this.whiteboardService.stampLinearEquation(evt.slope, evt.yIntercept, evt.label);
    this.boardMutated.emit();
  }

  protected onElementPinned(elementId: string | null): void {
    this.whiteboardService.pinElement(elementId);
    this.boardMutated.emit();
  }

  protected onElementLabeled(evt: { elementId: string; label: string }): void {
    this.whiteboardService.labelElement(evt.elementId, evt.label);
    this.boardMutated.emit();
  }

  protected onElementErased(elementId: string): void {
    this.whiteboardService.eraseElement(elementId);
    this.boardMutated.emit();
  }

  protected onStrokeErased(strokeId: string): void {
    this.whiteboardService.eraseStroke(strokeId);
    this.boardMutated.emit();
  }

  protected onBoardCleared(): void {
    this.whiteboardService.clearBoard();
    this.boardMutated.emit();
  }

  protected onUndo(): void {
    this.whiteboardService.undo();
    this.boardMutated.emit();
  }

  protected onRedo(): void {
    this.whiteboardService.redo();
    this.boardMutated.emit();
  }
}
