import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  output,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import {
  CapturedSnapshot,
  WhiteboardCommand,
  WhiteboardSnapshotMimeType,
} from '@core/models/whiteboard.model';
import { WhiteboardService } from '@core/services/whiteboard.service';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { WhiteboardComponent } from '@shared/whiteboard/whiteboard.component';
import { EMPTY, catchError, distinctUntilChanged, switchMap } from 'rxjs';

export interface WhiteboardStudentColorSource {
  readonly id: string;
  readonly name: string;
  readonly display_text_color?: string | null;
}

@Component({
  selector: 'app-session-whiteboard',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [WhiteboardComponent],
  templateUrl: './session-whiteboard.component.html',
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

  protected readonly viewState = this.whiteboardService.viewState;
  protected readonly elements = this.whiteboardService.elements;
  protected readonly freehandStrokes = this.whiteboardService.freehandStrokes;
  protected readonly focusedElementId = this.whiteboardService.focusedElementId;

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

  constructor() {
    toObservable(this.runId)
      .pipe(
        distinctUntilChanged(),
        switchMap((activeRunId) => {
          if (!activeRunId) {
            return EMPTY;
          }
          return this.whiteboardService.loadState(activeRunId).pipe(
            catchError((err: unknown) => {
              this.loadFailed.emit(
                extractHttpErrorMessage(err, 'Failed to restore whiteboard state.'),
              );
              return EMPTY;
            }),
          );
        }),
        takeUntilDestroyed(this.destroyRef),
      )
      .subscribe();

    this.destroyRef.onDestroy(() => {
      this.whiteboardService.reset();
    });
  }

  captureSnapshot(
    preferredMimeType: WhiteboardSnapshotMimeType = 'image/webp',
  ): CapturedSnapshot | null {
    return this.whiteboardRef()?.captureSnapshot(preferredMimeType) ?? null;
  }

  protected onAction(command: WhiteboardCommand): void {
    this.whiteboardService.dispatch(command);
    this.boardMutated.emit();
  }
}
