import { HttpClient } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import {
  CapturedSnapshot,
  FreehandStroke,
  WhiteboardAction,
  WhiteboardCommand,
  WhiteboardConflictDetail,
  WhiteboardElement,
  WhiteboardStateResponse,
  WhiteboardTurnPayload,
  WhiteboardUpdateEventPayload,
  WhiteboardViewState,
} from '@core/models/whiteboard.model';
import {
  MAX_ARRAY_DIM,
  MAX_GROUP_ITEMS,
  MAX_NUMBER_LINE_MARKS,
  MIN_ARRAY_DIM,
  MIN_GROUP_ITEMS,
  capFreehandStrokes,
  generateLocalElementId,
  simplifyPolylineRdp,
} from '@core/utils/whiteboard.util';
import { Observable, tap } from 'rxjs';
import { environment } from '../../../environments/environment';

interface BoardSnapshot {
  readonly elements: WhiteboardElement[];
  readonly freehandStrokes: FreehandStroke[];
  readonly pendingTeacherOps: WhiteboardAction[];
  readonly focusedElementId: string | null;
  readonly freehandChanged: boolean;
}

interface WhiteboardState {
  readonly present: BoardSnapshot;
  readonly past: readonly BoardSnapshot[];
  readonly future: readonly BoardSnapshot[];
  readonly boardVersion: number;
  readonly narratedBoard: string;
  readonly conflictNotice: string;
}

const MAX_UNDO_HISTORY = 30;

const EMPTY_SNAPSHOT: BoardSnapshot = {
  elements: [],
  freehandStrokes: [],
  pendingTeacherOps: [],
  focusedElementId: null,
  freehandChanged: false,
};

const INITIAL_STATE: WhiteboardState = {
  present: EMPTY_SNAPSHOT,
  past: [],
  future: [],
  boardVersion: 0,
  narratedBoard: '',
  conflictNotice: '',
};

@Injectable({
  providedIn: 'root',
})
export class WhiteboardService {
  private readonly http = inject(HttpClient);
  private readonly _state = signal<WhiteboardState>(INITIAL_STATE);

  readonly boardVersion = computed(() => this._state().boardVersion);
  readonly elements = computed(() => this._state().present.elements);
  readonly freehandStrokes = computed(() => this._state().present.freehandStrokes);
  readonly pendingTeacherOps = computed(() => this._state().present.pendingTeacherOps);
  readonly focusedElementId = computed(() => this._state().present.focusedElementId);
  readonly narratedBoard = computed(() => this._state().narratedBoard);
  readonly freehandChanged = computed(() => this._state().present.freehandChanged);
  readonly conflictNotice = computed(() => this._state().conflictNotice);
  readonly canUndo = computed(() => this._state().past.length > 0);
  readonly canRedo = computed(() => this._state().future.length > 0);

  readonly viewState = computed<WhiteboardViewState>(() => {
    const state = this._state();
    return {
      boardVersion: state.boardVersion,
      narratedBoard: state.narratedBoard,
      canUndo: state.past.length > 0,
      canRedo: state.future.length > 0,
      conflictNotice: state.conflictNotice,
    };
  });

  dispatch(command: WhiteboardCommand): void {
    switch (command.type) {
      case 'addStroke':
        this.addFreehandStroke(command.stroke);
        break;
      case 'stampGroup':
        this.stampEqualGroup(command.itemCount, command.label);
        break;
      case 'stampLine':
        this.stampLinearEquation(command.slope, command.yIntercept, command.label);
        break;
      case 'stampBox':
        this.stampBox(command.label);
        break;
      case 'stampNote':
        this.stampTextNote(command.text, command.label);
        break;
      case 'stampArray':
        this.stampArray(command.rows, command.cols, command.label);
        break;
      case 'stampNumberLine':
        this.stampNumberLine(
          command.minValue,
          command.maxValue,
          command.markedValues,
          command.label,
        );
        break;
      case 'pinElement':
        this.pinElement(command.elementId);
        break;
      case 'labelElement':
        this.labelElement(command.elementId, command.label);
        break;
      case 'eraseElement':
        this.eraseElement(command.elementId);
        break;
      case 'eraseStroke':
        this.eraseStroke(command.strokeId);
        break;
      case 'clearBoard':
        this.clearBoard();
        break;
      case 'undo':
        this.undo();
        break;
      case 'redo':
        this.redo();
        break;
    }
  }

  loadState(runId: string): Observable<WhiteboardStateResponse> {
    const url = `${environment.baseUrl}/api/v1/sessions/${encodeURIComponent(runId)}/whiteboard`;
    return this.http.get<WhiteboardStateResponse>(url).pipe(
      tap((state) => {
        this._state.set({
          present: {
            elements: state.elements ?? [],
            freehandStrokes: state.freehand_strokes ?? [],
            pendingTeacherOps: [],
            focusedElementId: null,
            freehandChanged: false,
          },
          past: [],
          future: [],
          boardVersion: state.board_version,
          narratedBoard: state.narrated_board ?? '',
          conflictNotice: '',
        });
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
    this._state.set({
      present: {
        elements: payload.elements,
        freehandStrokes: payload.freehand_strokes,
        pendingTeacherOps: [],
        focusedElementId: payload.focused_element_id ?? null,
        freehandChanged: false,
      },
      past: [],
      future: [],
      boardVersion: payload.board_version,
      narratedBoard: payload.narrated_board,
      conflictNotice: '',
    });
  }

  syncBoardVersion(version: number | undefined): void {
    if (typeof version === 'number' && Number.isFinite(version) && version >= 0) {
      this._state.update((state) => ({ ...state, boardVersion: version }));
    }
  }

  reconcileConflict(detail: WhiteboardConflictDetail): void {
    this._state.update((state) => {
      const serverStrokeIds = new Set(detail.freehand_strokes.map((s) => s.id));
      const unsavedLocal = state.present.freehandStrokes.filter((s) => !serverStrokeIds.has(s.id));
      return {
        ...state,
        boardVersion: detail.board_version,
        conflictNotice:
          'Board updated from server. Your unsent marks were kept—please submit again.',
        present: {
          ...state.present,
          elements: detail.elements,
          freehandStrokes: capFreehandStrokes([...detail.freehand_strokes, ...unsavedLocal]),
        },
      };
    });
  }

  addFreehandStroke(stroke: FreehandStroke): void {
    const simplified: FreehandStroke = {
      ...stroke,
      points: simplifyPolylineRdp(stroke.points ?? []),
    };
    this.mutatePresent((present) => ({
      ...present,
      freehandStrokes: capFreehandStrokes([...present.freehandStrokes, simplified]),
      freehandChanged: true,
    }));
  }

  eraseStroke(strokeId: string): void {
    this.mutatePresent((present) => ({
      ...present,
      freehandStrokes: present.freehandStrokes.filter((s) => s.id !== strokeId),
      freehandChanged: true,
    }));
  }

  eraseElement(elementId: string): void {
    this.mutatePresent((present) => ({
      ...present,
      elements: present.elements.filter((el) => el.id !== elementId),
      pendingTeacherOps: [...present.pendingTeacherOps, { action: 'erase', element_id: elementId }],
      focusedElementId: present.focusedElementId === elementId ? null : present.focusedElementId,
    }));
  }

  stampEqualGroup(itemCount: number, label: string): void {
    const id = generateLocalElementId('group');
    const count = Math.max(MIN_GROUP_ITEMS, Math.min(MAX_GROUP_ITEMS, Math.round(itemCount)));
    this.mutatePresent((present, state) => {
      const groupNumber = present.elements.filter((el) => el.kind === 'equal_groups').length + 1;
      const trimmed = label.trim() || `Group ${groupNumber}`;
      const nextTurn = state.boardVersion + 1;
      const element: WhiteboardElement = {
        id,
        kind: 'equal_groups',
        created_by: 'teacher',
        created_at_turn: nextTurn,
        last_modified_by: 'teacher',
        last_modified_at_turn: nextTurn,
        params: { item_count: count, label: trimmed },
      };
      return {
        ...present,
        elements: [...present.elements, element],
        pendingTeacherOps: [
          ...present.pendingTeacherOps,
          { action: 'add_group', element_id: id, item_count: count, label: trimmed },
        ],
      };
    });
  }

  stampLinearEquation(slope: number, yIntercept: number, label: string): void {
    const id = generateLocalElementId('line');
    const trimmed = label.trim() || `y = ${slope}x + ${yIntercept}`;
    this.mutatePresent((present, state) => {
      const nextTurn = state.boardVersion + 1;
      const element: WhiteboardElement = {
        id,
        kind: 'coordinate_plane',
        created_by: 'teacher',
        created_at_turn: nextTurn,
        last_modified_by: 'teacher',
        last_modified_at_turn: nextTurn,
        params: { slope, y_intercept: yIntercept, label: trimmed },
      };
      return {
        ...present,
        elements: [...present.elements, element],
        pendingTeacherOps: [
          ...present.pendingTeacherOps,
          {
            action: 'plot_linear_equation',
            element_id: id,
            slope,
            y_intercept: yIntercept,
            label: trimmed,
          },
        ],
      };
    });
  }

  stampBox(label: string): void {
    const id = generateLocalElementId('box');
    this.mutatePresent((present, state) => {
      const boxNumber = present.elements.filter((el) => el.kind === 'box').length + 1;
      const trimmed = label.trim() || `Box ${boxNumber}`;
      const nextTurn = state.boardVersion + 1;
      const element: WhiteboardElement = {
        id,
        kind: 'box',
        created_by: 'teacher',
        created_at_turn: nextTurn,
        last_modified_by: 'teacher',
        last_modified_at_turn: nextTurn,
        params: { label: trimmed },
      };
      return {
        ...present,
        elements: [...present.elements, element],
        pendingTeacherOps: [
          ...present.pendingTeacherOps,
          { action: 'add_box', element_id: id, label: trimmed },
        ],
      };
    });
  }

  stampTextNote(text: string, label: string): void {
    const trimmedText = text.trim();
    if (!trimmedText) return;
    const id = generateLocalElementId('note');
    this.mutatePresent((present, state) => {
      const noteNumber = present.elements.filter((el) => el.kind === 'text_note').length + 1;
      const trimmedLabel = label.trim() || `Note ${noteNumber}`;
      const nextTurn = state.boardVersion + 1;
      const element: WhiteboardElement = {
        id,
        kind: 'text_note',
        created_by: 'teacher',
        created_at_turn: nextTurn,
        last_modified_by: 'teacher',
        last_modified_at_turn: nextTurn,
        params: { text: trimmedText, label: trimmedLabel },
      };
      return {
        ...present,
        elements: [...present.elements, element],
        pendingTeacherOps: [
          ...present.pendingTeacherOps,
          { action: 'add_text_note', element_id: id, text: trimmedText, label: trimmedLabel },
        ],
      };
    });
  }

  stampArray(rows: number, cols: number, label: string): void {
    const safeRows = Math.max(MIN_ARRAY_DIM, Math.min(MAX_ARRAY_DIM, Math.round(rows)));
    const safeCols = Math.max(MIN_ARRAY_DIM, Math.min(MAX_ARRAY_DIM, Math.round(cols)));
    const id = generateLocalElementId('array');
    const trimmed = label.trim() || `${safeRows}×${safeCols} Array`;
    this.mutatePresent((present, state) => {
      const nextTurn = state.boardVersion + 1;
      const element: WhiteboardElement = {
        id,
        kind: 'array',
        created_by: 'teacher',
        created_at_turn: nextTurn,
        last_modified_by: 'teacher',
        last_modified_at_turn: nextTurn,
        params: { rows: safeRows, cols: safeCols, label: trimmed },
      };
      return {
        ...present,
        elements: [...present.elements, element],
        pendingTeacherOps: [
          ...present.pendingTeacherOps,
          { action: 'add_array', element_id: id, rows: safeRows, cols: safeCols, label: trimmed },
        ],
      };
    });
  }

  stampNumberLine(
    minValue: number,
    maxValue: number,
    markedValues: readonly number[],
    label: string,
  ): void {
    if (!Number.isFinite(minValue) || !Number.isFinite(maxValue) || minValue >= maxValue) return;
    const id = generateLocalElementId('nline');
    const marks = markedValues.filter((v) => Number.isFinite(v)).slice(0, MAX_NUMBER_LINE_MARKS);
    const trimmed = label.trim() || `Number Line (${minValue}..${maxValue})`;
    this.mutatePresent((present, state) => {
      const nextTurn = state.boardVersion + 1;
      const element: WhiteboardElement = {
        id,
        kind: 'number_line',
        created_by: 'teacher',
        created_at_turn: nextTurn,
        last_modified_by: 'teacher',
        last_modified_at_turn: nextTurn,
        params: {
          min_value: minValue,
          max_value: maxValue,
          ...(marks.length > 0 ? { marked_values: marks } : {}),
          label: trimmed,
        },
      };
      return {
        ...present,
        elements: [...present.elements, element],
        pendingTeacherOps: [
          ...present.pendingTeacherOps,
          {
            action: 'add_number_line',
            element_id: id,
            min_value: minValue,
            max_value: maxValue,
            ...(marks.length > 0 ? { marked_values: marks } : {}),
            label: trimmed,
          },
        ],
      };
    });
  }

  labelElement(elementId: string, label: string): void {
    const trimmed = label.trim();
    if (!trimmed) return;
    this.mutatePresent((present) => ({
      ...present,
      elements: present.elements.map((el) => {
        if (el.id !== elementId) return el;
        const imperfections = el.imperfections?.filter((flag) => flag !== 'missing_labels');
        return {
          ...el,
          params: { ...(el.params ?? {}), label: trimmed },
          ...(imperfections !== undefined ? { imperfections } : {}),
        };
      }),
      pendingTeacherOps: [
        ...present.pendingTeacherOps,
        { action: 'label_element', element_id: elementId, label: trimmed },
      ],
    }));
  }

  pinElement(elementId: string | null): void {
    this._state.update((state) => ({
      ...state,
      present: {
        ...state.present,
        focusedElementId: state.present.focusedElementId === elementId ? null : elementId,
      },
    }));
  }

  clearBoard(): void {
    this.mutatePresent(() => ({
      elements: [],
      freehandStrokes: [],
      focusedElementId: null,
      pendingTeacherOps: [{ action: 'clear_board' }],
      freehandChanged: true,
    }));
  }

  undo(): void {
    this._state.update((state) => {
      if (state.past.length === 0) return state;
      const previous = state.past[state.past.length - 1];
      return {
        ...state,
        present: previous,
        past: state.past.slice(0, -1),
        future: [...state.future, state.present],
      };
    });
  }

  redo(): void {
    this._state.update((state) => {
      if (state.future.length === 0) return state;
      const next = state.future[state.future.length - 1];
      return {
        ...state,
        present: next,
        past: [...state.past, state.present],
        future: state.future.slice(0, -1),
      };
    });
  }

  buildTurnPayload(captureSnapshot?: () => CapturedSnapshot | null): WhiteboardTurnPayload {
    const { present, boardVersion } = this._state();
    const ops = present.pendingTeacherOps;
    const freehandChanged = present.freehandChanged;
    const focused = present.focusedElementId;
    const payload: WhiteboardTurnPayload = {
      base_version: boardVersion,
      board_diff: ops,
      freehand_changed: freehandChanged,
      ...(freehandChanged ? { freehand_strokes: present.freehandStrokes } : {}),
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
    this._state.set(INITIAL_STATE);
  }

  private mutatePresent(
    updater: (present: BoardSnapshot, state: WhiteboardState) => BoardSnapshot,
  ): void {
    this._state.update((state) => ({
      ...state,
      present: updater(state.present, state),
      past: [...state.past.slice(-(MAX_UNDO_HISTORY - 1)), state.present],
      future: [],
    }));
  }
}
