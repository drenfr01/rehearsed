import { HttpClient } from '@angular/common/http';
import { Injectable, effect, inject, signal } from '@angular/core';
import {
  ChatRequest,
  ChatResponse,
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
import { ClassroomAudioService } from '@core/services/classroom-audio.service';
import { DEFAULT_PCM_SAMPLE_RATE } from '@core/services/pcm-audio-player.service';
import { SseClient, SseEvent } from '@core/services/sse-client.service';
import { base64ToUint8Array } from '@core/utils/base64.util';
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
  writeStorageJson,
  writeStorageString,
} from '@core/utils/chat-graph.util';
import { Observable, finalize, map, of, switchMap, tap, throwError } from 'rxjs';
import { environment } from '../../../environments/environment';

@Injectable({
  providedIn: 'root',
})
export class ChatGraphService {
  private readonly httpClient = inject(HttpClient);
  private readonly sseClient = inject(SseClient);
  private readonly classroomAudio = inject(ClassroomAudioService);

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
  ): Observable<SseEvent> {
    const trimmed = teacherText.trim();
    if (!trimmed) {
      return throwError(() => new Error('Message text cannot be empty.'));
    }
    return this.ensureActiveRunId(scenarioId).pipe(
      switchMap((runId) => this.executeTurnStream(runId, trimmed, targetAgentId)),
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

  sendLegacyAudioMessage(audioBase64: string, scenarioId?: number): Observable<ChatResponse> {
    const humanMessage: Message = { role: 'user', content: 'Transcribing...' };
    this.graphMessages.update((messages) => [...messages, humanMessage]);
    this.inlineFeedback.set([]);
    this.feedbackStatus.set('pending');

    const chatRequest: ChatRequest = {
      is_resumption: true,
      resumption_text: '',
      resumption_approved: false,
      messages: [],
      audio_base64: audioBase64,
      scenario_id: scenarioId,
    };
    return this.httpClient
      .post<ChatResponse>(`${environment.baseUrl}/api/v1/chatbot/chat`, chatRequest)
      .pipe(tap((response) => this.handleLegacyAudioResponse(response)));
  }

  resetGraphMessages(): void {
    this.pendingInitialPrompt = null;
    this.classroomAudio.clearCache();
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

  private executeTurnStream(
    runId: string,
    teacherText: string,
    targetAgentId: string | null,
  ): Observable<SseEvent> {
    this.classroomAudio.stopPlayback();
    const turnId = generateTurnId();
    const userMessage: Message = { role: 'user', content: teacherText, turn_id: turnId };
    this.graphMessages.update((messages) => [...messages, userMessage]);
    this.inlineFeedback.set([]);
    this.feedbackStatus.set('pending');
    this.warnings.set([]);
    this.isStreaming.set(true);

    const request: SessionTurnRequest = {
      turn_id: turnId,
      teacher_text: teacherText,
      target_agent_id: targetAgentId,
      include_audio: true,
    };
    const url = `${environment.baseUrl}/api/v1/sessions/${runId}/turn`;
    return this.sseClient.postStream(url, request).pipe(
      tap((event) => {
        const typed = toSseTurnEvent(event.event, event.data);
        if (typed) {
          this.handleSseEvent(typed);
        }
      }),
      finalize(() => {
        if (this.classroomAudio.commitPcmChunks(turnId)) {
          this.graphMessages.update((messages) => markMessageHasAudio(messages, turnId));
        }
        this.isStreaming.set(false);
        if (this.feedbackStatus() === 'pending') {
          this.feedbackStatus.set(null);
        }
      }),
    );
  }

  private handleSseEvent(event: SseTurnEvent): void {
    switch (event.event) {
      case SSE_EVENT_TYPES.STUDENT_TEXT_DELTA:
        this.graphMessages.update((messages) => applyTextDeltaToMessages(messages, event.data));
        break;
      case SSE_EVENT_TYPES.STUDENT_RESPONSE:
        this.graphMessages.update((messages) =>
          applyStudentResponseToMessages(messages, event.data),
        );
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
        this.inlineFeedback.set(event.data.items);
        this.feedbackStatus.set('ready');
        break;
      case SSE_EVENT_TYPES.GUARDRAIL_BLOCKED:
        this.classroomAudio.discardPendingPcm(event.data.turn_id);
        this.graphMessages.update((messages) => removeTurnMessages(messages, event.data.turn_id));
        this.feedbackStatus.set('failed');
        this.warnings.update((items) => [...items, event.data.message]);
        break;
      case SSE_EVENT_TYPES.WARNING:
        this.warnings.update((items) => [...items, event.data.message]);
        break;
      case SSE_EVENT_TYPES.ERROR:
        this.classroomAudio.discardPendingPcm(event.data.turn_id);
        this.feedbackStatus.set('failed');
        this.warnings.update((items) => [...items, event.data.message]);
        break;
      case SSE_EVENT_TYPES.DONE:
        if (this.classroomAudio.commitPcmChunks(event.data.turn_id)) {
          this.graphMessages.update((messages) =>
            markMessageHasAudio(messages, event.data.turn_id),
          );
        }
        this.isStreaming.set(false);
        if (event.data.status === 'failed') {
          this.feedbackStatus.set('failed');
        }
        break;
    }
  }

  private handleLegacyAudioResponse(response: ChatResponse): void {
    const transcribed = response.transcribed_text;
    if (transcribed) {
      this.transcribedText.set(transcribed);
    }
    this.graphMessages.update((messages) => {
      const updated = [...messages];
      const lastUserIdx = updated.length - 1;
      if (lastUserIdx >= 0 && updated[lastUserIdx].content === 'Transcribing...' && transcribed) {
        updated[lastUserIdx] = { ...updated[lastUserIdx], content: transcribed };
      }
      const lastStudent = response.student_responses?.at(-1);
      if (lastStudent) {
        const key = lastStudent.audio_id ?? generateTurnId();
        if (lastStudent.audio_base64) {
          this.classroomAudio.cacheAudio(key, lastStudent.audio_base64, 'audio/mpeg');
        }
        updated.push({
          role: 'assistant',
          content: lastStudent.student_response,
          student_id: lastStudent.student_details.id,
          student_name: lastStudent.student_details.name,
          turn_id: key,
          has_audio: !!lastStudent.audio_base64,
        });
      }
      return updated;
    });

    if (response.inline_feedback?.length) {
      this.inlineFeedback.set(response.inline_feedback);
      this.feedbackStatus.set('ready');
    } else {
      this.feedbackStatus.set(null);
    }
  }
}
