import {
  Message,
  SSE_EVENT_TYPES,
  SseTurnEvent,
  StudentResponsePayload,
  StudentTextDeltaPayload,
} from '@core/models/chat-graph.model';

export function readStorageString(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function writeStorageString(key: string, value: string | null): void {
  try {
    if (value) {
      localStorage.setItem(key, value);
    } else {
      localStorage.removeItem(key);
    }
  } catch (error) {
    console.warn(`Failed to persist ${key} to localStorage:`, error);
  }
}

export function readStorageJson<T>(key: string, fallback: T): T {
  const raw = readStorageString(key);
  if (!raw) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch (error) {
    console.warn(`Failed to parse ${key} from localStorage:`, error);
    return fallback;
  }
}

export function writeStorageJson<T>(key: string, value: T): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (error) {
    console.warn(`Failed to persist ${key} to localStorage:`, error);
  }
}

export function stripAudioForStorage(messages: Message[]): Message[] {
  return messages.map((message) => {
    if (!message.audio_base64) return message;
    const { audio_base64: _removed, ...rest } = message;
    return { ...rest, has_audio: true };
  });
}

export function generateTurnId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `turn-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function userAudioKey(turnId: string): string {
  return `user-${turnId}`;
}

export function applyTextDeltaToMessages(
  messages: Message[],
  payload: StudentTextDeltaPayload,
): Message[] {
  if (!payload.delta) return messages;
  const idx = messages.findIndex(
    (message) => message.role === 'assistant' && message.turn_id === payload.turn_id,
  );
  if (idx === -1) {
    return [
      ...messages,
      {
        role: 'assistant',
        content: payload.delta,
        turn_id: payload.turn_id,
        student_id: payload.student_id,
        student_name: payload.student_name,
      },
    ];
  }
  return messages.map((message, index) =>
    index === idx
      ? {
          ...message,
          content: message.content + payload.delta,
          student_id: message.student_id ?? payload.student_id,
          student_name: message.student_name ?? payload.student_name,
        }
      : message,
  );
}

export function applyStudentResponseToMessages(
  messages: Message[],
  payload: StudentResponsePayload,
): Message[] {
  const idx = messages.findIndex(
    (message) => message.role === 'assistant' && message.turn_id === payload.turn_id,
  );
  const updated: Message = {
    role: 'assistant',
    content: payload.text,
    student_id: payload.student_id,
    student_name: payload.student_name,
    turn_id: payload.turn_id,
  };
  if (idx === -1) {
    return [...messages, updated];
  }
  return messages.map((message, index) => (index === idx ? { ...message, ...updated } : message));
}

export function markMessageHasAudio(messages: Message[], turnId: string): Message[] {
  const idx = messages.findIndex(
    (message) => message.role === 'assistant' && message.turn_id === turnId,
  );
  if (idx === -1) return messages;
  return messages.map((message, index) =>
    index === idx ? { ...message, has_audio: true } : message,
  );
}

export function removeTurnMessages(messages: Message[], turnId: string): Message[] {
  return messages.filter((message) => message.turn_id !== turnId);
}

const KNOWN_SSE_EVENTS = new Set<string>(Object.values(SSE_EVENT_TYPES));

function isSseTurnEvent(eventName: string, data: unknown): data is SseTurnEvent['data'] {
  return KNOWN_SSE_EVENTS.has(eventName) && typeof data === 'object' && data !== null;
}

export function toSseTurnEvent(eventName: string, data: unknown): SseTurnEvent | null {
  if (!isSseTurnEvent(eventName, data)) return null;
  return { event: eventName, data } as SseTurnEvent;
}
