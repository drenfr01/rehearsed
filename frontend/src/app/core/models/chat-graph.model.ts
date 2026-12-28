type role = 'user' | 'assistant';

export interface Message {
  role: role;
  content: string;
  student_name?: string;
  student_id?: string;
  turn_id?: string;
  audio_base64?: string;
  audio_id?: string;
  audio_mime_type?: string;
  audio_sample_rate?: number;
}

export interface SummaryFeedbackResponse {
  lesson_summary: string;
  key_moments: string;
  overall_feedback: string;
  your_strengths: string;
  areas_for_growth: string;
  next_steps: string;
  celebration: string;
}

export type FeedbackStatus = 'pending' | 'ready' | 'failed';

export interface SessionRunResponse {
  id: string;
  scenario_id: number;
  mode: 'classroom' | 'one_on_one';
  orchestrator_backend: 'langgraph' | 'adk';
}

export interface SessionSummaryFeedbackApiResponse {
  run_id: string;
  summary_feedback: SummaryFeedbackResponse | string;
}

export interface UtteranceTranscribedPayload {
  turn_id: string;
  text: string;
  target_student_id?: string | null;
  stt_ms?: number;
}

export interface StudentTextDeltaPayload {
  turn_id: string;
  delta: string;
}

export interface StudentResponsePayload {
  turn_id: string;
  student_id: string;
  student_name: string;
  text: string;
  display_text_color?: string;
  voice_name?: string;
}

export interface StudentAudioPayload {
  turn_id: string;
  student_id?: string;
  voice_name?: string;
  mime_type?: string;
  audio_base64: string;
}

export interface StudentAudioChunkPayload {
  turn_id: string;
  chunk_index: number;
  audio_base64: string;
  sample_rate: number;
  mime_type: string;
  student_id?: string;
  voice_name?: string;
}

export interface InlineFeedbackPayload {
  turn_id: string;
  items: string[];
}

export interface GuardrailBlockedPayload {
  turn_id: string;
  message: string;
  board_version?: number;
}

export interface TurnWarningPayload {
  turn_id: string;
  code: string;
  message: string;
}

export interface TurnErrorPayload {
  turn_id: string;
  message: string;
  board_version?: number;
}

export interface TurnDonePayload {
  turn_id: string;
  status: 'completed' | 'blocked' | 'failed';
  replayed?: boolean;
  board_version?: number;
}
