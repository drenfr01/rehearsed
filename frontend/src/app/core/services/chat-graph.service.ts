import { HttpClient } from '@angular/common/http';
import { Injectable, effect, inject, signal } from '@angular/core';
import { Observable, catchError, finalize, map, of, switchMap, tap, throwError } from 'rxjs';
import { environment } from '../../../environments/environment';
import {
  FeedbackStatus,
  GuardrailBlockedPayload,
  InlineFeedbackPayload,
  Message,
  SessionRunResponse,
  SessionSummaryFeedbackApiResponse,
  StudentAudioChunkPayload,
  StudentAudioPayload,
  StudentResponsePayload,
  StudentTextDeltaPayload,
  SummaryFeedbackResponse,
  TurnDonePayload,
  TurnErrorPayload,
  TurnWarningPayload,
  UtteranceTranscribedPayload,
} from '../models/chat-graph.model';
import { WhiteboardTurnPayload, WhiteboardUpdateEventPayload } from '../models/whiteboard.model';
import { isWhiteboardConflictDetail } from '../utils/whiteboard.util';
import { DEFAULT_PCM_SAMPLE_RATE, PcmAudioPlayerService } from './pcm-audio-player.service';
import { SseClient, SseEvent, SseHttpError } from './sse-client.service';
import { WhiteboardService } from './whiteboard.service';

function base64ToBytes(base64: string): Uint8Array {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = '';
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

@Injectable({
  providedIn: 'root',
})
export class ChatGraphService {
  private readonly httpClient = inject(HttpClient);
  private readonly sseClient = inject(SseClient);
  private readonly pcmPlayer = inject(PcmAudioPlayerService);
  private readonly whiteboardService = inject(WhiteboardService);

  private readonly GRAPH_MESSAGES_KEY = 'chat_graph_messages';
  private readonly INLINE_FEEDBACK_KEY = 'chat_inline_feedback';
  private readonly ACTIVE_RUN_ID_KEY = 'chat_active_run_id';
  private readonly MAX_AUDIO_CACHE_ENTRIES = 20;

  private readonly audioCache = new Map<string, string>();
  private readonly pcmChunksByTurn = new Map<string, Uint8Array[]>();
  private readonly activeRunId = signal<string | null>(this.loadActiveRunId());
  private readonly graphMessages = signal<Message[]>(this.loadGraphMessagesFromStorage());
  private readonly summaryFeedback = signal<SummaryFeedbackResponse | string>('');
  private readonly inlineFeedback = signal<string[]>(this.loadInlineFeedbackFromStorage());
  private readonly feedbackStatus = signal<FeedbackStatus | null>(null);
  private readonly transcribedText = signal<string>('');
  private readonly warnings = signal<string[]>([]);
  private readonly isStreaming = signal<boolean>(false);

  readonly loadedActiveRunId = this.activeRunId.asReadonly();
  readonly loadedGraphMessages = this.graphMessages.asReadonly();
  readonly loadedInlineFeedback = this.inlineFeedback.asReadonly();
  readonly loadedFeedbackStatus = this.feedbackStatus.asReadonly();
  readonly loadedSummaryFeedback = this.summaryFeedback.asReadonly();
  readonly loadedTranscribedText = this.transcribedText.asReadonly();
  readonly loadedWarnings = this.warnings.asReadonly();
  readonly loadedIsStreaming = this.isStreaming.asReadonly();

  constructor() {
    effect(() => {
      const messages = this.stripAudioForStorage(this.graphMessages());
      try {
        localStorage.setItem(this.GRAPH_MESSAGES_KEY, JSON.stringify(messages));
      } catch (error) {
        console.warn('Failed to persist graph messages to localStorage:', error);
      }
    });

    effect(() => {
      const feedback = this.inlineFeedback();
      try {
        localStorage.setItem(this.INLINE_FEEDBACK_KEY, JSON.stringify(feedback));
      } catch (error) {
        console.warn('Failed to persist inline feedback to localStorage:', error);
      }
    });

    effect(() => {
      const runId = this.activeRunId();
      try {
        if (runId) {
          localStorage.setItem(this.ACTIVE_RUN_ID_KEY, runId);
        } else {
          localStorage.removeItem(this.ACTIVE_RUN_ID_KEY);
        }
      } catch (error) {
        console.warn('Failed to persist active run id to localStorage:', error);
      }
    });
  }

  startClassroomRun(scenarioId: number, initialPrompt?: string): Observable<string> {
    this.resetGraphMessages();
    return this.createSessionRun(scenarioId).pipe(
      switchMap((runId) => {
        const prompt = initialPrompt?.trim();
        if (!prompt) {
          return of(runId);
        }
        return this.sendTurn(prompt, null, scenarioId).pipe(
          map(() => runId),
          switchMap((id, index) => (index === 0 ? of(id) : [])),
        );
      }),
    );
  }

  sendTurn(
    teacherText: string,
    targetAgentId: string | null = null,
    scenarioId?: number,
    whiteboardPayload?: WhiteboardTurnPayload,
  ): Observable<SseEvent> {
    const trimmed = teacherText.trim();
    if (!trimmed) {
      return throwError(() => new Error('Message text cannot be empty.'));
    }

    return this.ensureActiveRunId(scenarioId).pipe(
      switchMap((runId) =>
        this.executeTurnStream(runId, trimmed, targetAgentId, whiteboardPayload),
      ),
    );
  }

  endSessionAndFetchSummary(): Observable<SummaryFeedbackResponse | string> {
    const runId = this.activeRunId();
    if (!runId) {
      return throwError(() => new Error('No active classroom session to summarize.'));
    }

    return this.httpClient
      .post<SessionSummaryFeedbackApiResponse>(
        `${environment.baseUrl}/api/v1/sessions/${runId}/summary-feedback`,
        {},
      )
      .pipe(
        map((response) => response.summary_feedback),
        tap((summary) => this.summaryFeedback.set(summary)),
      );
  }

  sendAudioTurn(
    audioBase64: string,
    audioMimeType = 'audio/webm',
    targetAgentId: string | null = null,
    scenarioId?: number,
    whiteboardPayload?: WhiteboardTurnPayload,
  ): Observable<SseEvent> {
    if (!audioBase64.trim()) {
      return throwError(() => new Error('Recorded audio cannot be empty.'));
    }

    return this.ensureActiveRunId(scenarioId).pipe(
      switchMap((runId) =>
        this.executeAudioTurnStream(
          runId,
          audioBase64,
          audioMimeType,
          targetAgentId,
          whiteboardPayload,
        ),
      ),
    );
  }

  resetGraphMessages(): void {
    this.pcmPlayer.stop();
    this.whiteboardService.reset();
    this.audioCache.clear();
    this.pcmChunksByTurn.clear();
    this.activeRunId.set(null);
    this.graphMessages.set([]);
    this.inlineFeedback.set([]);
    this.feedbackStatus.set(null);
    this.summaryFeedback.set('');
    this.transcribedText.set('');
    this.warnings.set([]);
    this.isStreaming.set(false);
    localStorage.removeItem(this.GRAPH_MESSAGES_KEY);
    localStorage.removeItem(this.INLINE_FEEDBACK_KEY);
    localStorage.removeItem(this.ACTIVE_RUN_ID_KEY);
  }

  private createSessionRun(scenarioId: number): Observable<string> {
    return this.httpClient
      .post<SessionRunResponse>(`${environment.baseUrl}/api/v1/sessions`, {
        scenario_id: scenarioId,
        mode: 'classroom',
        orchestrator_backend: 'adk',
      })
      .pipe(
        map((response) => response.id),
        tap((runId) => this.activeRunId.set(runId)),
      );
  }

  private ensureActiveRunId(scenarioId?: number): Observable<string> {
    const current = this.activeRunId();
    if (current) {
      return of(current);
    }
    if (scenarioId === undefined) {
      return throwError(() => new Error('No active classroom session. Select a scenario first.'));
    }
    return this.createSessionRun(scenarioId);
  }

  private executeTurnStream(
    runId: string,
    teacherText: string,
    targetAgentId: string | null,
    whiteboardPayload?: WhiteboardTurnPayload,
  ): Observable<SseEvent> {
    this.pcmPlayer.stop();
    const turnId = this.generateTurnId();
    const userMessage: Message = { role: 'user', content: teacherText, turn_id: turnId };
    this.graphMessages.update((messages) => [...messages, userMessage]);
    this.inlineFeedback.set([]);
    this.feedbackStatus.set('pending');
    this.warnings.set([]);
    this.isStreaming.set(true);

    const url = `${environment.baseUrl}/api/v1/sessions/${runId}/turn`;
    return this.sseClient
      .postStream(url, {
        turn_id: turnId,
        teacher_text: teacherText,
        target_agent_id: targetAgentId,
        include_audio: true,
        ...(whiteboardPayload ?? {}),
      })
      .pipe(
        tap((event) => this.handleSseEvent(event)),
        catchError((err: unknown) => this.handleTurnHttpError(err)),
        finalize(() => {
          this.isStreaming.set(false);
          if (this.feedbackStatus() === 'pending') {
            this.feedbackStatus.set(null);
          }
        }),
      );
  }

  private executeAudioTurnStream(
    runId: string,
    audioBase64: string,
    audioMimeType: string,
    targetAgentId: string | null,
    whiteboardPayload?: WhiteboardTurnPayload,
  ): Observable<SseEvent> {
    this.pcmPlayer.stop();
    const turnId = this.generateTurnId();
    const placeholder: Message = { role: 'user', content: 'Transcribing...', turn_id: turnId };
    this.graphMessages.update((messages) => [...messages, placeholder]);
    this.inlineFeedback.set([]);
    this.feedbackStatus.set('pending');
    this.warnings.set([]);
    this.isStreaming.set(true);

    const url = `${environment.baseUrl}/api/v1/sessions/${runId}/turn`;
    return this.sseClient
      .postStream(url, {
        turn_id: turnId,
        audio_base64: audioBase64,
        audio_mime_type: audioMimeType || 'audio/webm',
        target_agent_id: targetAgentId,
        include_audio: true,
        ...(whiteboardPayload ?? {}),
      })
      .pipe(
        tap((event) => this.handleSseEvent(event)),
        catchError((err: unknown) => this.handleTurnHttpError(err)),
        finalize(() => {
          this.isStreaming.set(false);
          if (this.feedbackStatus() === 'pending') {
            this.feedbackStatus.set(null);
          }
        }),
      );
  }

  private handleTurnHttpError(err: unknown): Observable<never> {
    if (
      err instanceof SseHttpError &&
      err.status === 409 &&
      isWhiteboardConflictDetail(err.detail)
    ) {
      this.whiteboardService.reconcileConflict(err.detail);
    }
    return throwError(() => err);
  }

  private handleSseEvent(event: SseEvent): void {
    switch (event.event) {
      case 'utterance_transcribed':
        this.applyUtteranceTranscribed(event.data as unknown as UtteranceTranscribedPayload);
        break;
      case 'student_text_delta':
        this.applyTextDelta(event.data as unknown as StudentTextDeltaPayload);
        break;
      case 'student_response':
        this.applyStudentResponse(event.data as unknown as StudentResponsePayload);
        break;
      case 'whiteboard_update':
        this.whiteboardService.applyServerUpdate(
          event.data as unknown as WhiteboardUpdateEventPayload,
        );
        break;
      case 'student_audio':
        this.applyStudentAudio(event.data as unknown as StudentAudioPayload);
        break;
      case 'student_audio_chunk':
        this.applyStudentAudioChunk(event.data as unknown as StudentAudioChunkPayload);
        break;
      case 'inline_feedback':
        this.applyInlineFeedbackEvent(event.data as unknown as InlineFeedbackPayload);
        break;
      case 'guardrail_blocked':
        this.applyGuardrailBlocked(event.data as unknown as GuardrailBlockedPayload);
        break;
      case 'warning':
        this.applyWarningEvent(event.data as unknown as TurnWarningPayload);
        break;
      case 'error':
        this.applyErrorEvent(event.data as unknown as TurnErrorPayload);
        break;
      case 'done': {
        const donePayload = event.data as unknown as TurnDonePayload;
        this.whiteboardService.syncBoardVersion(donePayload.board_version);
        this.isStreaming.set(false);
        if (donePayload.status === 'failed') {
          this.feedbackStatus.set('failed');
        }
        break;
      }
      default:
        break;
    }
  }

  private applyUtteranceTranscribed(payload: UtteranceTranscribedPayload): void {
    const text = (payload.text || '').trim();
    this.transcribedText.set(text);
    if (!text) return;
    this.graphMessages.update((messages) =>
      messages.map((m) =>
        m.role === 'user' && m.turn_id === payload.turn_id ? { ...m, content: text } : m,
      ),
    );
  }

  private applyTextDelta(payload: StudentTextDeltaPayload): void {
    if (!payload.delta) return;
    this.graphMessages.update((messages) => {
      const idx = messages.findIndex(
        (m) => m.role === 'assistant' && m.turn_id === payload.turn_id,
      );
      if (idx === -1) {
        return [
          ...messages,
          { role: 'assistant', content: payload.delta, turn_id: payload.turn_id },
        ];
      }
      const next = [...messages];
      next[idx] = { ...next[idx], content: next[idx].content + payload.delta };
      return next;
    });
  }

  private applyStudentResponse(payload: StudentResponsePayload): void {
    this.graphMessages.update((messages) => {
      const idx = messages.findIndex(
        (m) => m.role === 'assistant' && m.turn_id === payload.turn_id,
      );
      const finalized: Message = {
        role: 'assistant',
        content: payload.text,
        student_name: payload.student_name,
        student_id: payload.student_id,
        turn_id: payload.turn_id,
      };
      if (idx === -1) {
        return [...messages, finalized];
      }
      const next = [...messages];
      next[idx] = { ...next[idx], ...finalized };
      return next;
    });
  }

  private applyStudentAudio(payload: StudentAudioPayload): void {
    if (!payload.audio_base64 || !payload.turn_id) return;
    this.cacheAudio(payload.turn_id, payload.audio_base64);
    this.graphMessages.update((messages) =>
      messages.map((m) =>
        m.role === 'assistant' && m.turn_id === payload.turn_id
          ? {
              ...m,
              audio_base64: payload.audio_base64,
              audio_id: payload.turn_id,
              audio_mime_type: payload.mime_type ?? 'audio/mpeg',
            }
          : m,
      ),
    );
  }

  private applyStudentAudioChunk(payload: StudentAudioChunkPayload): void {
    if (!payload.audio_base64 || !payload.turn_id) return;
    const sampleRate = payload.sample_rate || DEFAULT_PCM_SAMPLE_RATE;
    const chunkBytes = base64ToBytes(payload.audio_base64);
    this.pcmPlayer.enqueuePcmBytes(chunkBytes, sampleRate);

    const existing = this.pcmChunksByTurn.get(payload.turn_id) ?? [];
    existing.push(chunkBytes);
    this.pcmChunksByTurn.set(payload.turn_id, existing);

    const totalLen = existing.reduce((sum, part) => sum + part.byteLength, 0);
    const merged = new Uint8Array(totalLen);
    let offset = 0;
    for (const part of existing) {
      merged.set(part, offset);
      offset += part.byteLength;
    }
    const combinedBase64 = bytesToBase64(merged);
    this.cacheAudio(payload.turn_id, combinedBase64);
    this.graphMessages.update((messages) =>
      messages.map((m) =>
        m.role === 'assistant' && m.turn_id === payload.turn_id
          ? {
              ...m,
              audio_base64: combinedBase64,
              audio_id: payload.turn_id,
              audio_mime_type: payload.mime_type || 'audio/pcm',
              audio_sample_rate: sampleRate,
            }
          : m,
      ),
    );
  }

  private applyInlineFeedbackEvent(payload: InlineFeedbackPayload): void {
    const items = Array.isArray(payload.items) ? payload.items : [];
    this.inlineFeedback.set(items);
    this.feedbackStatus.set('ready');
  }

  private applyGuardrailBlocked(payload: GuardrailBlockedPayload): void {
    this.whiteboardService.syncBoardVersion(payload.board_version);
    this.graphMessages.update((messages) =>
      messages.filter((m) => !(m.role === 'assistant' && m.turn_id === payload.turn_id)),
    );
    this.warnings.update((items) => [...items, payload.message]);
    this.feedbackStatus.set(null);
  }

  private applyWarningEvent(payload: TurnWarningPayload): void {
    if (payload.message) {
      this.warnings.update((items) => [...items, payload.message]);
    }
    if (payload.code === 'inline_feedback_unavailable') {
      this.feedbackStatus.set('failed');
    }
  }

  private applyErrorEvent(payload: TurnErrorPayload): void {
    this.whiteboardService.syncBoardVersion(payload.board_version);
    if (payload.message) {
      this.warnings.update((items) => [...items, payload.message]);
    }
    this.feedbackStatus.set('failed');
  }

  private stripAudioForStorage(messages: Message[]): Message[] {
    return messages.map((msg) => {
      const rest: Message = { ...msg };
      delete rest.audio_base64;
      return rest;
    });
  }

  private cacheAudio(cacheKey: string, audioBase64: string): void {
    if (this.audioCache.has(cacheKey)) {
      this.audioCache.delete(cacheKey);
    }
    this.audioCache.set(cacheKey, audioBase64);

    while (this.audioCache.size > this.MAX_AUDIO_CACHE_ENTRIES) {
      const oldestKey = this.audioCache.keys().next().value;
      if (oldestKey === undefined) break;
      this.audioCache.delete(oldestKey);
      this.graphMessages.update((messages) =>
        messages.map((m) =>
          m.audio_id === oldestKey || m.turn_id === oldestKey
            ? { ...m, audio_base64: undefined }
            : m,
        ),
      );
    }
  }

  private generateTurnId(): string {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID();
    }
    return `turn-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  }

  private loadActiveRunId(): string | null {
    try {
      return localStorage.getItem(this.ACTIVE_RUN_ID_KEY);
    } catch {
      return null;
    }
  }

  private loadGraphMessagesFromStorage(): Message[] {
    try {
      const stored = localStorage.getItem(this.GRAPH_MESSAGES_KEY);
      return stored ? (JSON.parse(stored) as Message[]) : [];
    } catch (error) {
      console.error('Error loading graph messages from localStorage:', error);
      return [];
    }
  }

  private loadInlineFeedbackFromStorage(): string[] {
    try {
      const stored = localStorage.getItem(this.INLINE_FEEDBACK_KEY);
      return stored ? (JSON.parse(stored) as string[]) : [];
    } catch (error) {
      console.error('Error loading inline feedback from localStorage:', error);
      return [];
    }
  }
}
