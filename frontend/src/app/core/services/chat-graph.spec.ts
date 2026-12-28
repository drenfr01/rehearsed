import { provideHttpClient, withXhr } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Subject, of } from 'rxjs';
import { environment } from '../../../environments/environment';
import { ChatGraphService } from './chat-graph.service';
import { PcmAudioPlayerService } from './pcm-audio-player.service';
import { SseClient, SseEvent } from './sse-client.service';

describe('ChatGraphService', () => {
  let service: ChatGraphService;
  let httpTesting: HttpTestingController;
  let sseClientSpy: jasmine.SpyObj<SseClient>;
  let pcmPlayerSpy: jasmine.SpyObj<PcmAudioPlayerService>;

  beforeEach(() => {
    localStorage.clear();
    sseClientSpy = jasmine.createSpyObj<SseClient>('SseClient', [
      'postStream',
      'unlockAudioPlayback',
    ]);
    sseClientSpy.postStream.and.returnValue(of());
    pcmPlayerSpy = jasmine.createSpyObj<PcmAudioPlayerService>('PcmAudioPlayerService', [
      'enqueuePcmBytes',
      'stop',
    ]);

    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withXhr()),
        provideHttpClientTesting(),
        { provide: SseClient, useValue: sseClientSpy },
        { provide: PcmAudioPlayerService, useValue: pcmPlayerSpy },
      ],
    });
    service = TestBed.inject(ChatGraphService);
    httpTesting = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  it('starts with empty state', () => {
    expect(service.loadedActiveRunId()).toBeNull();
    expect(service.loadedGraphMessages()).toEqual([]);
    expect(service.loadedInlineFeedback()).toEqual([]);
    expect(service.loadedSummaryFeedback()).toBe('');
    expect(service.loadedFeedbackStatus()).toBeNull();
    expect(service.loadedWarnings()).toEqual([]);
    expect(service.loadedIsStreaming()).toBeFalse();
  });

  it('creates an ADK classroom run and streams the initial prompt when provided', () => {
    const stream$ = new Subject<SseEvent>();
    sseClientSpy.postStream.and.returnValue(stream$);

    let receivedRunId = '';
    service.startClassroomRun(1, 'How many fish go in each tank?').subscribe((id) => {
      receivedRunId = id;
    });

    const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/sessions`);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({
      scenario_id: 1,
      mode: 'classroom',
      orchestrator_backend: 'adk',
    });
    req.flush({
      id: 'run-123',
      scenario_id: 1,
      mode: 'classroom',
      orchestrator_backend: 'adk',
    });

    expect(service.loadedActiveRunId()).toBe('run-123');
    expect(sseClientSpy.postStream).toHaveBeenCalledTimes(1);
    const [turnUrl, turnBody] = sseClientSpy.postStream.calls.mostRecent().args;
    expect(turnUrl).toBe(`${environment.baseUrl}/api/v1/sessions/run-123/turn`);
    const turnId = (turnBody as { turn_id: string }).turn_id;

    stream$.next({ event: 'student_text_delta', data: { turn_id: turnId, delta: 'Four ' } });
    stream$.next({ event: 'student_text_delta', data: { turn_id: turnId, delta: 'tanks!' } });
    stream$.next({
      event: 'student_response',
      data: {
        turn_id: turnId,
        student_id: 'student_1_ash',
        student_name: 'Ash',
        text: 'Four tanks!',
      },
    });
    stream$.next({
      event: 'student_audio_chunk',
      data: {
        turn_id: turnId,
        chunk_index: 0,
        audio_base64: 'QUJDRA==',
        sample_rate: 24000,
        mime_type: 'audio/pcm',
      },
    });
    stream$.next({
      event: 'inline_feedback',
      data: { turn_id: turnId, items: ['Great open prompt!'] },
    });
    stream$.next({ event: 'done', data: { turn_id: turnId, status: 'completed' } });
    stream$.complete();

    expect(receivedRunId).toBe('run-123');
    expect(service.loadedIsStreaming()).toBeFalse();
    expect(service.loadedInlineFeedback()).toEqual(['Great open prompt!']);
    expect(service.loadedFeedbackStatus()).toBe('ready');
    expect(pcmPlayerSpy.enqueuePcmBytes).toHaveBeenCalledTimes(1);

    const assistant = service.loadedGraphMessages().find((m) => m.role === 'assistant');
    expect(assistant?.content).toBe('Four tanks!');
    expect(assistant?.student_name).toBe('Ash');
    expect(assistant?.audio_base64).toBe('QUJDRA==');
    expect(assistant?.audio_mime_type).toBe('audio/pcm');
    expect(assistant?.audio_sample_rate).toBe(24000);

    TestBed.flushEffects();
    const persisted = JSON.parse(localStorage.getItem('chat_graph_messages') || '[]') as Array<
      Record<string, unknown>
    >;
    expect(persisted.find((m) => m['role'] === 'assistant')?.['audio_base64']).toBeUndefined();
    expect(localStorage.getItem('chat_active_run_id')).toBe('run-123');
  });

  it('handles guardrail_blocked, warning, and error SSE events cleanly', () => {
    localStorage.setItem('chat_active_run_id', 'run-warn');
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(withXhr()),
        provideHttpClientTesting(),
        { provide: SseClient, useValue: sseClientSpy },
      ],
    });
    service = TestBed.inject(ChatGraphService);

    const stream$ = new Subject<SseEvent>();
    sseClientSpy.postStream.and.returnValue(stream$);

    service.sendTurn('Try this').subscribe();
    const turnId = (sseClientSpy.postStream.calls.mostRecent().args[1] as { turn_id: string })
      .turn_id;

    stream$.next({ event: 'student_text_delta', data: { turn_id: turnId, delta: 'Partial' } });
    stream$.next({
      event: 'guardrail_blocked',
      data: { turn_id: turnId, message: 'Blocked by policy.' },
    });
    stream$.next({
      event: 'warning',
      data: {
        turn_id: turnId,
        code: 'inline_feedback_unavailable',
        message: 'Inline feedback unavailable.',
      },
    });
    stream$.complete();

    expect(service.loadedGraphMessages().some((m) => m.role === 'assistant')).toBeFalse();
    expect(service.loadedWarnings()).toEqual([
      'Blocked by policy.',
      'Inline feedback unavailable.',
    ]);
    expect(service.loadedFeedbackStatus()).toBe('failed');
  });

  it('evicts oldest cached audio entries past 20 and swallows QuotaExceededError', () => {
    spyOn(console, 'warn');
    service.startClassroomRun(1).subscribe();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/sessions`).flush({
      id: 'run-lru',
      scenario_id: 1,
      mode: 'classroom',
      orchestrator_backend: 'adk',
    });

    const turnIds: string[] = [];
    for (let i = 0; i < 21; i++) {
      const stream$ = new Subject<SseEvent>();
      sseClientSpy.postStream.and.returnValue(stream$);
      service.sendTurn(`Q${i}`).subscribe();
      const turnId = (sseClientSpy.postStream.calls.mostRecent().args[1] as { turn_id: string })
        .turn_id;
      turnIds.push(turnId);
      stream$.next({
        event: 'student_response',
        data: { turn_id: turnId, student_id: 's1', student_name: 'Ash', text: `A${i}` },
      });
      stream$.next({ event: 'student_audio', data: { turn_id: turnId, audio_base64: `b64-${i}` } });
      stream$.complete();
    }

    const firstMsg = service
      .loadedGraphMessages()
      .find((m) => m.turn_id === turnIds[0] && m.role === 'assistant');
    const lastMsg = service
      .loadedGraphMessages()
      .find((m) => m.turn_id === turnIds[20] && m.role === 'assistant');
    expect(firstMsg?.audio_base64).toBeUndefined();
    expect(lastMsg?.audio_base64).toBe('b64-20');

    spyOn(localStorage, 'setItem').and.throwError(
      new DOMException('Quota exceeded', 'QuotaExceededError'),
    );
    service.sendTurn('Extra').subscribe();
    expect(() => TestBed.flushEffects()).not.toThrow();
    expect(console.warn).toHaveBeenCalled();
  });

  it('streams an audio turn and replaces Transcribing placeholder on utterance_transcribed', () => {
    const stream$ = new Subject<SseEvent>();
    sseClientSpy.postStream.and.returnValue(stream$);

    service.startClassroomRun(1).subscribe();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/sessions`).flush({
      id: 'run-audio',
      scenario_id: 1,
      mode: 'classroom',
      orchestrator_backend: 'adk',
    });

    service.sendAudioTurn('YWJj', 'audio/webm').subscribe();
    const [url, body] = sseClientSpy.postStream.calls.mostRecent().args;
    expect(url).toBe(`${environment.baseUrl}/api/v1/sessions/run-audio/turn`);
    const turnId = (body as { turn_id: string }).turn_id;

    expect(service.loadedGraphMessages()[0].content).toBe('Transcribing...');

    stream$.next({
      event: 'utterance_transcribed',
      data: { turn_id: turnId, text: 'Sage, explain your slope.', stt_ms: 85 },
    });
    stream$.next({
      event: 'student_response',
      data: { turn_id: turnId, student_id: 's2', student_name: 'Sage', text: 'Rise over run!' },
    });
    stream$.next({ event: 'done', data: { turn_id: turnId, status: 'completed' } });
    stream$.complete();

    expect(service.loadedTranscribedText()).toBe('Sage, explain your slope.');
    expect(service.loadedGraphMessages()[0].content).toBe('Sage, explain your slope.');
    expect(service.loadedGraphMessages()[1].student_name).toBe('Sage');
  });

  it('fetches server-side summary feedback on endSessionAndFetchSummary', () => {
    service.startClassroomRun(1).subscribe();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/sessions`).flush({
      id: 'run-sum',
      scenario_id: 1,
      mode: 'classroom',
      orchestrator_backend: 'adk',
    });

    let result: unknown;
    service.endSessionAndFetchSummary().subscribe((val) => (result = val));

    const req = httpTesting.expectOne(
      `${environment.baseUrl}/api/v1/sessions/run-sum/summary-feedback`,
    );
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({});
    req.flush({ run_id: 'run-sum', summary_feedback: 'Strong lesson!' });

    expect(result).toBe('Strong lesson!');
    expect(service.loadedSummaryFeedback()).toBe('Strong lesson!');
  });

  it('clears state and localStorage on resetGraphMessages', () => {
    localStorage.setItem('chat_graph_messages', JSON.stringify([{ role: 'user', content: 'hi' }]));
    localStorage.setItem('chat_inline_feedback', JSON.stringify(['good']));
    localStorage.setItem('chat_active_run_id', 'run-abc');

    service.resetGraphMessages();

    expect(service.loadedActiveRunId()).toBeNull();
    expect(service.loadedGraphMessages()).toEqual([]);
    expect(service.loadedInlineFeedback()).toEqual([]);
    expect(localStorage.getItem('chat_graph_messages')).toBeNull();
    expect(localStorage.getItem('chat_inline_feedback')).toBeNull();
    expect(localStorage.getItem('chat_active_run_id')).toBeNull();
  });
});
