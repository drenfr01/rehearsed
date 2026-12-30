import type {
  SessionSummaryFeedbackResponse,
  SessionTurnRequest,
  SimulationSessionCreateRequest,
  SimulationSessionResponse,
  SummaryFeedbackResponse,
} from '@core/api';
import type {
  WhiteboardConflictDetail,
  WhiteboardUpdateEventPayload,
} from '@core/models/whiteboard.model';

export type {
  SessionSummaryFeedbackResponse,
  SessionTurnRequest,
  SimulationSessionCreateRequest,
  SimulationSessionResponse,
  SummaryFeedbackResponse,
};

type MessageRole = 'user' | 'assistant';

export interface Message {
  role: MessageRole;
  content: string;
  student_name?: string;
  student_id?: string;
  turn_id?: string;
  has_audio?: boolean;
  audio_base64?: string;
}

export type FeedbackStatus = 'pending' | 'ready' | 'failed';

export const SSE_EVENT_TYPES = {
  UTTERANCE_TRANSCRIBED: 'utterance_transcribed',
  STUDENT_TEXT_DELTA: 'student_text_delta',
  STUDENT_RESPONSE: 'student_response',
  WHITEBOARD_UPDATE: 'whiteboard_update',
  WHITEBOARD_CONFLICT: 'whiteboard_conflict',
  STUDENT_AUDIO_CHUNK: 'student_audio_chunk',
  STUDENT_AUDIO: 'student_audio',
  INLINE_FEEDBACK: 'inline_feedback',
  GUARDRAIL_BLOCKED: 'guardrail_blocked',
  WARNING: 'warning',
  ERROR: 'error',
  DONE: 'done',
} as const;

interface UtteranceTranscribedPayload {
  turn_id: string;
  text: string;
  target_student_id?: string | null;
  stt_ms?: number;
}

export interface StudentTextDeltaPayload {
  turn_id: string;
  delta: string;
  student_id?: string;
  student_name?: string;
  voice_name?: string;
}

export interface StudentResponsePayload {
  turn_id: string;
  student_id: string;
  student_name: string;
  text: string;
  display_text_color?: string;
  voice_name?: string;
}

interface StudentAudioChunkPayload {
  turn_id: string;
  chunk_index: number;
  mime_type?: string;
  sample_rate?: number;
  audio_base64: string;
  student_id?: string;
  voice_name?: string;
}

interface StudentAudioPayload {
  turn_id: string;
  student_id?: string;
  voice_name?: string;
  mime_type?: string;
  audio_base64: string;
}

interface InlineFeedbackPayload {
  turn_id: string;
  items: string[];
}

interface GuardrailBlockedPayload {
  turn_id: string;
  message: string;
  board_version?: number;
}

interface TurnWarningPayload {
  turn_id: string;
  code: string;
  message: string;
}

interface TurnErrorPayload {
  turn_id: string;
  message: string;
  board_version?: number;
}

interface TurnDonePayload {
  turn_id: string;
  status: 'completed' | 'blocked' | 'failed';
  replayed?: boolean;
  board_version?: number;
  tts_ttfa_ms?: number;
}

export type SseTurnEvent =
  | { event: typeof SSE_EVENT_TYPES.UTTERANCE_TRANSCRIBED; data: UtteranceTranscribedPayload }
  | { event: typeof SSE_EVENT_TYPES.STUDENT_TEXT_DELTA; data: StudentTextDeltaPayload }
  | { event: typeof SSE_EVENT_TYPES.STUDENT_RESPONSE; data: StudentResponsePayload }
  | { event: typeof SSE_EVENT_TYPES.WHITEBOARD_UPDATE; data: WhiteboardUpdateEventPayload }
  | { event: typeof SSE_EVENT_TYPES.WHITEBOARD_CONFLICT; data: WhiteboardConflictDetail }
  | { event: typeof SSE_EVENT_TYPES.STUDENT_AUDIO_CHUNK; data: StudentAudioChunkPayload }
  | { event: typeof SSE_EVENT_TYPES.STUDENT_AUDIO; data: StudentAudioPayload }
  | { event: typeof SSE_EVENT_TYPES.INLINE_FEEDBACK; data: InlineFeedbackPayload }
  | { event: typeof SSE_EVENT_TYPES.GUARDRAIL_BLOCKED; data: GuardrailBlockedPayload }
  | { event: typeof SSE_EVENT_TYPES.WARNING; data: TurnWarningPayload }
  | { event: typeof SSE_EVENT_TYPES.ERROR; data: TurnErrorPayload }
  | { event: typeof SSE_EVENT_TYPES.DONE; data: TurnDonePayload };
