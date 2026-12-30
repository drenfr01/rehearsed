import { HttpClient } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import {
  CapturedSnapshot,
  FreehandStroke,
  WhiteboardAction,
  WhiteboardConflictDetail,
  WhiteboardElement,
  WhiteboardStateResponse,
  WhiteboardTurnPayload,
  WhiteboardUpdateEventPayload,
} from '@core/models/whiteboard.model';
import {
  capFreehandStrokes,
  generateLocalElementId,
  simplifyPolylineRdp,
} from '@core/utils/whiteboard.util';
import { Observable, tap } from 'rxjs';
import { environment } from '../../../environments/environment';

interface BoardSnapshot {
  elements: WhiteboardElement[];
  freehandStrokes: FreehandStroke[];
  pendingTeacherOps: WhiteboardAction[];
  focusedElementId: string | null;
  freehandChanged: boolean;
}

const MAX_UNDO_HISTORY = 30;

@Injectable({
  providedIn: 'root',
})
export class WhiteboardService {
  private readonly http = inject(HttpClient);

  private readonly _boardVersion = signal(0);
  private readonly _elements = signal<WhiteboardElement[]>([]);
  private readonly _freehandStrokes = signal<FreehandStroke[]>([]);
  private readonly _pendingTeacherOps = signal<WhiteboardAction[]>([]);
  private readonly _focusedElementId = signal<string | null>(null);
  private readonly _narratedBoard = signal('');
  private readonly _freehandChanged = signal(false);
  private readonly _conflictNotice = signal('');
  private readonly _undoStack = signal<BoardSnapshot[]>([]);
  private readonly _redoStack = signal<BoardSnapshot[]>([]);

  readonly boardVersion = this._boardVersion.asReadonly();
  readonly elements = this._elements.asReadonly();
  readonly freehandStrokes = this._freehandStrokes.asReadonly();
  readonly pendingTeacherOps = this._pendingTeacherOps.asReadonly();
  readonly focusedElementId = this._focusedElementId.asReadonly();
  readonly narratedBoard = this._narratedBoard.asReadonly();
  readonly freehandChanged = this._freehandChanged.asReadonly();
  readonly conflictNotice = this._conflictNotice.asReadonly();
  readonly canUndo = computed(() => this._undoStack().length > 0);
  readonly canRedo = computed(() => this._redoStack().length > 0);

  loadState(runId: string): Observable<WhiteboardStateResponse> {
    const url = `${environment.baseUrl}/api/v1/sessions/${encodeURIComponent(runId)}/whiteboard`;
    return this.http.get<WhiteboardStateResponse>(url).pipe(
      tap((state) => {
        this._boardVersion.set(state.board_version);
        this._elements.set(state.elements ?? []);
        this._freehandStrokes.set(state.freehand_strokes ?? []);
        this._narratedBoard.set(state.narrated_board ?? '');
        this._pendingTeacherOps.set([]);
        this._focusedElementId.set(null);
        this._freehandChanged.set(false);
        this._conflictNotice.set('');
        this._undoStack.set([]);
        this._redoStack.set([]);
      }),
    );
  }

  applyServerUpdate(payload: WhiteboardUpdateEventPayload): void {
    if (payload.conflict) {
      this.reconcileConflict({
        message: 'Whiteboard version conflict.',
        board_version: payload.board_version,
        elements: payload.elements,
        freehand_strokes: payload.freehand_strokes,
      });
      return;
    }
    this._boardVersion.set(payload.board_version);
    this._elements.set(payload.elements);
    this._freehandStrokes.set(payload.freehand_strokes);
    this._narratedBoard.set(payload.narrated_board);
    this._focusedElementId.set(payload.focused_element_id ?? null);
    this._pendingTeacherOps.set([]);
    this._freehandChanged.set(false);
    this._conflictNotice.set('');
    this._undoStack.set([]);
    this._redoStack.set([]);
  }

  syncBoardVersion(version: number | undefined): void {
    if (typeof version === 'number' && Number.isFinite(version) && version >= 0) {
      this._boardVersion.set(version);
    }
  }

  reconcileConflict(detail: WhiteboardConflictDetail): void {
    const serverStrokeIds = new Set(detail.freehand_strokes.map((s) => s.id));
    const unsavedLocal = this._freehandStrokes().filter((s) => !serverStrokeIds.has(s.id));
    this._boardVersion.set(detail.board_version);
    this._elements.set(detail.elements);
    this._freehandStrokes.set(capFreehandStrokes([...detail.freehand_strokes, ...unsavedLocal]));
    this._conflictNotice.set(
      'Board updated from server. Your unsent marks were kept—please submit again.',
    );
  }

  addFreehandStroke(stroke: FreehandStroke): void {
    this.pushUndoSnapshot();
    const simplified: FreehandStroke = {
      ...stroke,
      points: simplifyPolylineRdp(stroke.points ?? []),
    };
    this._freehandStrokes.update((strokes) => capFreehandStrokes([...strokes, simplified]));
    this._freehandChanged.set(true);
  }

  eraseStroke(strokeId: string): void {
    this.pushUndoSnapshot();
    this._freehandStrokes.update((strokes) => strokes.filter((s) => s.id !== strokeId));
    this._freehandChanged.set(true);
  }

  eraseElement(elementId: string): void {
    this.pushUndoSnapshot();
    this._elements.update((els) => els.filter((el) => el.id !== elementId));
    this._pendingTeacherOps.update((ops) => [...ops, { action: 'erase', element_id: elementId }]);
    if (this._focusedElementId() === elementId) {
      this._focusedElementId.set(null);
    }
  }

  stampEqualGroup(itemCount: number, label: string): void {
    this.pushUndoSnapshot();
    const id = generateLocalElementId('group');
    const groupNumber = this._elements().filter((el) => el.kind === 'equal_groups').length + 1;
    const trimmed = label.trim() || `Group ${groupNumber}`;
    const count = Math.max(1, Math.min(50, Math.round(itemCount)));
    const nextTurn = this._boardVersion() + 1;
    const element: WhiteboardElement = {
      id,
      kind: 'equal_groups',
      created_by: 'teacher',
      created_at_turn: nextTurn,
      last_modified_by: 'teacher',
      last_modified_at_turn: nextTurn,
      params: { item_count: count, label: trimmed },
    };
    this._elements.update((els) => [...els, element]);
    this._pendingTeacherOps.update((ops) => [
      ...ops,
      { action: 'add_group', element_id: id, item_count: count, label: trimmed },
    ]);
  }

  stampLinearEquation(slope: number, yIntercept: number, label: string): void {
    this.pushUndoSnapshot();
    const id = generateLocalElementId('line');
    const trimmed = label.trim() || `y = ${slope}x + ${yIntercept}`;
    const nextTurn = this._boardVersion() + 1;
    const element: WhiteboardElement = {
      id,
      kind: 'coordinate_plane',
      created_by: 'teacher',
      created_at_turn: nextTurn,
      last_modified_by: 'teacher',
      last_modified_at_turn: nextTurn,
      params: { slope, y_intercept: yIntercept, label: trimmed },
    };
    this._elements.update((els) => [...els, element]);
    this._pendingTeacherOps.update((ops) => [
      ...ops,
      {
        action: 'plot_linear_equation',
        element_id: id,
        slope,
        y_intercept: yIntercept,
        label: trimmed,
      },
    ]);
  }

  labelElement(elementId: string, label: string): void {
    const trimmed = label.trim();
    if (!trimmed) return;
    this.pushUndoSnapshot();
    this._elements.update((els) =>
      els.map((el) =>
        el.id === elementId ? { ...el, params: { ...(el.params ?? {}), label: trimmed } } : el,
      ),
    );
    this._pendingTeacherOps.update((ops) => [
      ...ops,
      { action: 'label_element', element_id: elementId, label: trimmed },
    ]);
  }

  pinElement(elementId: string | null): void {
    this._focusedElementId.update((current) => (current === elementId ? null : elementId));
  }

  clearBoard(): void {
    this.pushUndoSnapshot();
    this._elements.set([]);
    this._freehandStrokes.set([]);
    this._focusedElementId.set(null);
    this._pendingTeacherOps.set([{ action: 'clear_board' }]);
    this._freehandChanged.set(true);
  }

  undo(): void {
    const stack = this._undoStack();
    if (stack.length === 0) return;
    const previous = stack[stack.length - 1];
    this._redoStack.update((redo) => [...redo, this.captureBoardSnapshot()]);
    this._undoStack.set(stack.slice(0, -1));
    this.restoreBoardSnapshot(previous);
  }

  redo(): void {
    const stack = this._redoStack();
    if (stack.length === 0) return;
    const next = stack[stack.length - 1];
    this._undoStack.update((undo) => [...undo, this.captureBoardSnapshot()]);
    this._redoStack.set(stack.slice(0, -1));
    this.restoreBoardSnapshot(next);
  }

  buildTurnPayload(captureSnapshot?: () => CapturedSnapshot | null): WhiteboardTurnPayload {
    const ops = this._pendingTeacherOps();
    const freehandChanged = this._freehandChanged();
    const focused = this._focusedElementId();
    const payload: WhiteboardTurnPayload = {
      base_version: this._boardVersion(),
      board_diff: ops,
      freehand_changed: freehandChanged,
      ...(freehandChanged ? { freehand_strokes: this._freehandStrokes() } : {}),
      ...(focused ? { focused_element_id: focused } : {}),
    };
    if ((freehandChanged || ops.length > 0) && captureSnapshot) {
      const snap = captureSnapshot();
      if (snap) {
        payload.snapshot_base64 = snap.base64;
        payload.snapshot_mime_type = snap.mimeType;
      }
    }
    return payload;
  }

  downloadResearchExport(runId: string, format: 'zip' | 'json' | 'csv' = 'zip'): Observable<Blob> {
    const url = `${environment.baseUrl}/api/v1/sessions/${encodeURIComponent(runId)}/export?format=${format}`;
    return this.http.get(url, { responseType: 'blob' });
  }

  reset(): void {
    this._boardVersion.set(0);
    this._elements.set([]);
    this._freehandStrokes.set([]);
    this._pendingTeacherOps.set([]);
    this._focusedElementId.set(null);
    this._narratedBoard.set('');
    this._freehandChanged.set(false);
    this._conflictNotice.set('');
    this._undoStack.set([]);
    this._redoStack.set([]);
  }

  private captureBoardSnapshot(): BoardSnapshot {
    return {
      elements: this._elements().map((el) => ({ ...el, params: { ...(el.params ?? {}) } })),
      freehandStrokes: this._freehandStrokes().map((s) => ({
        ...s,
        points: [...(s.points ?? [])],
      })),
      pendingTeacherOps: this._pendingTeacherOps().map((o) => ({ ...o })),
      focusedElementId: this._focusedElementId(),
      freehandChanged: this._freehandChanged(),
    };
  }

  private restoreBoardSnapshot(snapshot: BoardSnapshot): void {
    this._elements.set(snapshot.elements);
    this._freehandStrokes.set(snapshot.freehandStrokes);
    this._pendingTeacherOps.set(snapshot.pendingTeacherOps);
    this._focusedElementId.set(snapshot.focusedElementId);
    this._freehandChanged.set(snapshot.freehandChanged);
  }

  private pushUndoSnapshot(): void {
    const snapshot = this.captureBoardSnapshot();
    this._undoStack.update((stack) => [...stack.slice(-(MAX_UNDO_HISTORY - 1)), snapshot]);
    this._redoStack.set([]);
  }
}
