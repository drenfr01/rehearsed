import type {
  FreehandStroke,
  SketchArc,
  SketchArrow,
  SketchEllipse,
  SketchFillStyle,
  SketchLine,
  SketchPolyline,
  SketchRect,
  SketchText,
  SketchTextSize,
  WhiteboardAction,
  WhiteboardElement,
  WhiteboardSnapshotMimeType,
  WhiteboardStateResponse,
} from '@core/api';

export type {
  FreehandStroke,
  SketchArc,
  SketchArrow,
  SketchEllipse,
  SketchFillStyle,
  SketchLine,
  SketchPolyline,
  SketchRect,
  SketchText,
  SketchTextSize,
  WhiteboardAction,
  WhiteboardElement,
  WhiteboardSnapshotMimeType,
  WhiteboardStateResponse,
};

export type SketchShape =
  SketchRect | SketchEllipse | SketchLine | SketchArrow | SketchPolyline | SketchArc | SketchText;

export type WhiteboardTool = 'pen' | 'pin' | 'eraser' | 'label';

export interface WhiteboardViewState {
  readonly boardVersion: number;
  readonly narratedBoard: string;
  readonly canUndo: boolean;
  readonly canRedo: boolean;
  readonly conflictNotice: string;
}

export type WhiteboardCommand =
  | { readonly type: 'addStroke'; readonly stroke: FreehandStroke }
  | { readonly type: 'stampGroup'; readonly itemCount: number; readonly label: string }
  | {
      readonly type: 'stampLine';
      readonly slope: number;
      readonly yIntercept: number;
      readonly label: string;
    }
  | { readonly type: 'stampBox'; readonly label: string }
  | { readonly type: 'stampNote'; readonly text: string; readonly label: string }
  | {
      readonly type: 'stampArray';
      readonly rows: number;
      readonly cols: number;
      readonly label: string;
    }
  | {
      readonly type: 'stampNumberLine';
      readonly minValue: number;
      readonly maxValue: number;
      readonly markedValues: readonly number[];
      readonly label: string;
    }
  | { readonly type: 'pinElement'; readonly elementId: string | null }
  | { readonly type: 'labelElement'; readonly elementId: string; readonly label: string }
  | { readonly type: 'eraseElement'; readonly elementId: string }
  | { readonly type: 'eraseStroke'; readonly strokeId: string }
  | { readonly type: 'clearBoard' }
  | { readonly type: 'undo' }
  | { readonly type: 'redo' };

export interface WhiteboardTurnPayload {
  base_version: number;
  board_diff: WhiteboardAction[];
  freehand_strokes?: FreehandStroke[];
  freehand_changed: boolean;
  focused_element_id?: string;
  snapshot_base64?: string;
  snapshot_mime_type?: WhiteboardSnapshotMimeType;
}

export interface WhiteboardUpdateEventPayload {
  turn_id: string;
  board_version: number;
  elements: WhiteboardElement[];
  freehand_strokes: FreehandStroke[];
  narrated_board: string;
  student_actions: WhiteboardAction[];
  focused_element_id?: string | null;
  fallback_triggered: boolean;
  snapshot_file?: string | null;
  conflict?: boolean;
}

export interface WhiteboardConflictDetail {
  message: string;
  board_version: number;
  elements: WhiteboardElement[];
  freehand_strokes: FreehandStroke[];
}

export interface CapturedSnapshot {
  base64: string;
  mimeType: WhiteboardSnapshotMimeType;
}
