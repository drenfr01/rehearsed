import type {
  FreehandStroke,
  WhiteboardAction,
  WhiteboardElement,
  WhiteboardStateResponse,
} from '@core/api';

export type { FreehandStroke, WhiteboardAction, WhiteboardElement, WhiteboardStateResponse };

export type WhiteboardTool = 'pen' | 'pin' | 'eraser' | 'label';

export interface WhiteboardTurnPayload {
  base_version: number;
  board_diff: WhiteboardAction[];
  freehand_strokes?: FreehandStroke[];
  freehand_changed: boolean;
  focused_element_id?: string;
  snapshot_base64?: string;
  snapshot_mime_type?: string;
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
  mimeType: string;
}
