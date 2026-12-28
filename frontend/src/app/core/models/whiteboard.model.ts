type WhiteboardPrimitiveKind = 'equal_groups' | 'coordinate_plane';

type WhiteboardActionType =
  | 'add_group'
  | 'plot_linear_equation'
  | 'update_element'
  | 'label_element'
  | 'highlight'
  | 'link_color'
  | 'erase'
  | 'clear_board'
  | 'no_change';

type WhiteboardImperfectionFlag = 'missing_labels' | 'unequal_spacing' | 'crossed_out';

export type WhiteboardTool = 'pen' | 'pin' | 'eraser' | 'label';

interface WhiteboardElementParams {
  item_count?: number;
  slope?: number;
  y_intercept?: number;
  label?: string;
  color?: string;
  highlighted?: boolean;
  highlight_color?: string;
  linked_concept?: string;
}

export interface WhiteboardElement {
  id: string;
  kind: WhiteboardPrimitiveKind;
  created_by: string;
  created_at_turn: number;
  last_modified_by: string;
  last_modified_at_turn: number;
  params: WhiteboardElementParams;
  imperfections?: WhiteboardImperfectionFlag[];
}

export interface FreehandStroke {
  id: string;
  color: string;
  width: number;
  points: number[];
}

export interface WhiteboardAction {
  action: WhiteboardActionType;
  element_id?: string;
  label?: string;
  item_count?: number;
  slope?: number;
  y_intercept?: number;
  color?: string;
  linked_concept?: string;
  imperfections?: WhiteboardImperfectionFlag[];
}

export interface WhiteboardStateResponse {
  run_id: string;
  board_version: number;
  elements: WhiteboardElement[];
  freehand_strokes: FreehandStroke[];
  narrated_board: string;
}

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
