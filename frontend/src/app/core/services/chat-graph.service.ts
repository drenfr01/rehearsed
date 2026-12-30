import { HttpClient } from '@angular/common/http';
import { Injectable, effect, inject, signal } from '@angular/core';
import {
  FeedbackStatus,
  Message,
  SSE_EVENT_TYPES,
  SessionSummaryFeedbackResponse,
  SessionTurnRequest,
  SimulationSessionCreateRequest,
  SimulationSessionResponse,
  SseTurnEvent,
  SummaryFeedbackResponse,
} from '@core/models/chat-graph.model';
import { WhiteboardTurnPayload } from '@core/models/whiteboard.model';
import { ClassroomAudioService } from '@core/services/classroom-audio.service';
import { DEFAULT_PCM_SAMPLE_RATE } from '@core/services/pcm-audio-player.service';
import { SseClient, SseEvent, SseHttpError } from '@core/services/sse-client.service';
import { WhiteboardService } from '@core/services/whiteboard.service';
import { base64ToUint8Array, blobToBase64 } from '@core/utils/base64.util';
import {
  applyStudentResponseToMessages,
  applyTextDeltaToMessages,
  generateTurnId,
  markMessageHasAudio,
  readStorageJson,
  readStorageString,
  removeTurnMessages,
  stripAudioForStorage,
  toSseTurnEvent,
  userAudioKey,
  writeStorageJson,
  writeStorageString,
} from '@core/utils/chat-graph.util';
import { isWhiteboardConflictDetail } from '@core/utils/whiteboard.util';
import { Observable, catchError, finalize, from, map, of, switchMap, tap, throwError } from 'rxjs';
import { environment } from '../../../environments/environment';

const TRANSCRIBING_PLACEHOLDER = 'Transcribing...';

@Injectable({
  providedIn: 'root',
})
export class ChatGraphService {
  private readonly httpClient = inject(HttpClient);
  private readonly sseClient = inject(SseClient);
  private readonly classroomAudio = inject(ClassroomAudioService);
  private readonly whiteboardService = inject(WhiteboardService);

  private readonly GRAPH_MESSAGES_KEY = 'chat_graph_messages';
  private readonly INLINE_FEEDBACK_KEY = 'chat_inline_feedback';
  private readonly ACTIVE_RUN_ID_KEY = 'chat_active_run_id';

  private pendingInitialPrompt: string | null = null;
  private readonly activeRunId = signal<string | null>(readStorageString(this.ACTIVE_RUN_ID_KEY));
  private readonly graphMessages = signal<Message[]>(
    readStorageJson<Message[]>(this.GRAPH_MESSAGES_KEY, []),
  );
  private readonly summaryFeedback = signal<SummaryFeedbackResponse | string>('');
  private readonly inlineFeedback = signal<string[]>(
    readStorageJson<string[]>(this.INLINE_FEEDBACK_KEY, []),
  );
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
    effect(() =>
      writeStorageJson(this.GRAPH_MESSAGES_KEY, stripAudioForStorage(this.graphMessages())),
    );
    effect(() => writeStorageJson(this.INLINE_FEEDBACK_KEY, this.inlineFeedback()));
    effect(() => writeStorageString(this.ACTIVE_RUN_ID_KEY, this.activeRunId()));
  }

  startClassroomRun(scenarioId: number, initialPrompt?: string): Observable<string> {
    this.resetGraphMessages();
    const prompt = initialPrompt?.trim();
    this.pendingInitialPrompt = prompt ? prompt : null;
    return this.createSessionRun(scenarioId);
  }

  consumePendingInitialPrompt(): string | null {
    const prompt = this.pendingInitialPrompt;
    this.pendingInitialPrompt = null;
    return prompt;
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
        this.streamTurn(runId, trimmed, {
          teacher_text: trimmed,
          target_agent_id: targetAgentId,
          include_audio: true,
          ...(whiteboardPayload ?? {}),
        }),
      ),
    );
  }

  sendAudioTurn(
    audioBlob: Blob,
    targetAgentId: string | null = null,
    scenarioId?: number,
    whiteboardPayload?: WhiteboardTurnPayload,
  ): Observable<SseEvent> {
    if (audioBlob.size === 0) {
      return throwError(() => new Error('Audio recording is empty.'));
    }
    const rawMime = audioBlob.type || 'audio/webm';
    const normalizedMime = rawMime.split(';', 1)[0].trim().toLowerCase() || 'audio/webm';
    return from(blobToBase64(audioBlob)).pipe(
      switchMap((audioBase64) =>
        this.ensureActiveRunId(scenarioId).pipe(
          switchMap((runId) =>
            this.streamTurn(
              runId,
              TRANSCRIBING_PLACEHOLDER,
              {
                audio_base64: audioBase64,
                audio_mime_type: normalizedMime,
                target_agent_id: targetAgentId,
                include_audio: true,
                ...(whiteboardPayload ?? {}),
              },
              audioBlob,
            ),
          ),
        ),
      ),
    );
  }

  endSessionAndFetchSummary(): Observable<SummaryFeedbackResponse | string> {
    const runId = this.activeRunId();
    if (!runId) {
      return throwError(() => new Error('No active classroom session to summarize.'));
    }
    return this.httpClient
      .post<SessionSummaryFeedbackResponse>(
        `${environment.baseUrl}/api/v1/sessions/${runId}/summary-feedback`,
        {},
      )
      .pipe(
        map((response) => response.summary_feedback),
        tap((summary) => this.summaryFeedback.set(summary)),
      );
  }

  resetGraphMessages(): void {
    this.pendingInitialPrompt = null;
    this.classroomAudio.clearCache();
    this.whiteboardService.reset();
    this.activeRunId.set(null);
    this.graphMessages.set([]);
    this.inlineFeedback.set([]);
    this.feedbackStatus.set(null);
    this.summaryFeedback.set('');
    this.transcribedText.set('');
    this.warnings.set([]);
    this.isStreaming.set(false);
    writeStorageString(this.GRAPH_MESSAGES_KEY, null);
    writeStorageString(this.INLINE_FEEDBACK_KEY, null);
    writeStorageString(this.ACTIVE_RUN_ID_KEY, null);
  }

  private createSessionRun(scenarioId: number): Observable<string> {
    const payload: SimulationSessionCreateRequest = {
      scenario_id: scenarioId,
      mode: 'classroom',
      orchestrator_backend: 'adk',
    };
    return this.httpClient
      .post<SimulationSessionResponse>(`${environment.baseUrl}/api/v1/sessions`, payload)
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

  private streamTurn(
    runId: string,
    placeholderText: string,
    payload: Omit<SessionTurnRequest, 'turn_id'>,
    recordedAudio?: Blob,
  ): Observable<SseEvent> {
    this.classroomAudio.stopPlayback();
    const turnId = generateTurnId();
    if (recordedAudio) {
      this.classroomAudio.cacheBlob(userAudioKey(turnId), recordedAudio);
    }
    const userMessage: Message = {
      role: 'user',
      content: placeholderText,
      turn_id: turnId,
      ...(recordedAudio ? { has_audio: true } : {}),
    };
    this.graphMessages.update((messages) => [...messages, userMessage]);
    this.feedbackStatus.set('pending');
    this.warnings.set([]);
    this.isStreaming.set(true);

    const request: SessionTurnRequest = { turn_id: turnId, ...payload };
    const url = `${environment.baseUrl}/api/v1/sessions/${runId}/turn`;
    return this.sseClient.postStream(url, request).pipe(
      tap((event) => {
        const typed = toSseTurnEvent(event.event, event.data);
        if (typed) {
          this.handleSseEvent(typed);
        }
      }),
      catchError((err: unknown) => {
        if (
          err instanceof SseHttpError &&
          err.status === 409 &&
          isWhiteboardConflictDetail(err.detail)
        ) {
          this.whiteboardService.reconcileConflict(err.detail);
        }
        this.clearUnresolvedPlaceholder(turnId);
        return throwError(() => err);
      }),
      finalize(() => {
        if (this.classroomAudio.commitPcmChunks(turnId)) {
          this.graphMessages.update((messages) => markMessageHasAudio(messages, turnId));
        }
        this.clearUnresolvedPlaceholder(turnId);
        this.isStreaming.set(false);
        if (this.feedbackStatus() === 'pending') {
          this.feedbackStatus.set(null);
        }
      }),
    );
  }

  private handleSseEvent(event: SseTurnEvent): void {
    switch (event.event) {
      case SSE_EVENT_TYPES.UTTERANCE_TRANSCRIBED:
        this.applyUtteranceTranscribed(event.data.turn_id, event.data.text);
        break;
      case SSE_EVENT_TYPES.STUDENT_TEXT_DELTA:
        this.graphMessages.update((messages) => applyTextDeltaToMessages(messages, event.data));
        break;
      case SSE_EVENT_TYPES.STUDENT_RESPONSE:
        this.graphMessages.update((messages) =>
          applyStudentResponseToMessages(messages, event.data),
        );
        break;
      case SSE_EVENT_TYPES.WHITEBOARD_UPDATE:
        this.whiteboardService.applyServerUpdate(event.data);
        break;
      case SSE_EVENT_TYPES.WHITEBOARD_CONFLICT:
        this.whiteboardService.reconcileConflict(event.data);
        break;
      case SSE_EVENT_TYPES.STUDENT_AUDIO_CHUNK:
        if (event.data.audio_base64) {
          this.classroomAudio.appendPcmChunk(
            event.data.turn_id,
            base64ToUint8Array(event.data.audio_base64),
            event.data.sample_rate ?? DEFAULT_PCM_SAMPLE_RATE,
          );
        }
        break;
      case SSE_EVENT_TYPES.STUDENT_AUDIO:
        if (event.data.audio_base64) {
          this.classroomAudio.cacheAudio(
            event.data.turn_id,
            event.data.audio_base64,
            event.data.mime_type ?? 'audio/mpeg',
          );
          this.graphMessages.update((messages) =>
            markMessageHasAudio(messages, event.data.turn_id),
          );
        }
        break;
      case SSE_EVENT_TYPES.INLINE_FEEDBACK:
        if (event.data.items.length > 0) {
          this.inlineFeedback.update((existing) => [...existing, ...event.data.items]);
        }
        this.feedbackStatus.set('ready');
        break;
      case SSE_EVENT_TYPES.GUARDRAIL_BLOCKED:
        this.whiteboardService.syncBoardVersion(event.data.board_version);
        this.classroomAudio.discardPendingPcm(event.data.turn_id);
        this.graphMessages.update((messages) => removeTurnMessages(messages, event.data.turn_id));
        this.feedbackStatus.set('failed');
        this.warnings.update((items) => [...items, event.data.message]);
        break;
      case SSE_EVENT_TYPES.WARNING:
        this.warnings.update((items) => [...items, event.data.message]);
        break;
      case SSE_EVENT_TYPES.ERROR:
        this.whiteboardService.syncBoardVersion(event.data.board_version);
        this.classroomAudio.discardPendingPcm(event.data.turn_id);
        this.clearUnresolvedPlaceholder(event.data.turn_id);
        this.feedbackStatus.set('failed');
        this.warnings.update((items) => [...items, event.data.message]);
        break;
      case SSE_EVENT_TYPES.DONE:
        this.whiteboardService.syncBoardVersion(event.data.board_version);
        if (this.classroomAudio.commitPcmChunks(event.data.turn_id)) {
          this.graphMessages.update((messages) =>
            markMessageHasAudio(messages, event.data.turn_id),
          );
        }
        if (event.data.status === 'failed') {
          this.clearUnresolvedPlaceholder(event.data.turn_id);
          this.feedbackStatus.set('failed');
        }
        this.isStreaming.set(false);
        break;
    }
  }

  private applyUtteranceTranscribed(turnId: string, text: string): void {
    const trimmed = text.trim();
    if (!trimmed) {
      this.clearUnresolvedPlaceholder(turnId);
      return;
    }
    this.transcribedText.set(trimmed);
    this.graphMessages.update((messages) =>
      messages.map((message) =>
        message.role === 'user' && message.turn_id === turnId
          ? { ...message, content: trimmed }
          : message,
      ),
    );
  }

  private clearUnresolvedPlaceholder(turnId: string): void {
    this.graphMessages.update((messages) =>
      messages.filter(
        (message) =>
          !(
            message.role === 'user' &&
            message.turn_id === turnId &&
            message.content === TRANSCRIBING_PLACEHOLDER
          ),
      ),
    );
  }
}
