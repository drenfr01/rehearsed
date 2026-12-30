import { provideHttpClient } from '@angular/common/http';
import {
  HttpTestingController,
  TestRequest,
  provideHttpClientTesting,
} from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom, lastValueFrom, of } from 'rxjs';
import { environment } from '../../../environments/environment';
import { ChatGraphService } from './chat-graph.service';
import { ClassroomAudioService } from './classroom-audio.service';
import { SseClient, SseEvent } from './sse-client.service';

async function waitForHttpRequest(
  httpMock: HttpTestingController,
  url: string,
  maxAttempts = 50,
  intervalMs = 10,
): Promise<TestRequest> {
  let matched = httpMock.match(url);
  for (let attempt = 0; attempt < maxAttempts && matched.length === 0; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
    matched = httpMock.match(url);
  }
  expect(matched.length).toBe(1);
  return matched[0];
}

describe('ChatGraphService', () => {
  let service: ChatGraphService;
  let httpMock: HttpTestingController;
  let sseSpy: jasmine.SpyObj<SseClient>;
  let audioService: ClassroomAudioService;

  beforeEach(() => {
    localStorage.clear();
    sseSpy = jasmine.createSpyObj<SseClient>('SseClient', ['postStream']);
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: SseClient, useValue: sseSpy },
      ],
    });
    service = TestBed.inject(ChatGraphService);
    httpMock = TestBed.inject(HttpTestingController);
    audioService = TestBed.inject(ClassroomAudioService);
  });

  afterEach(() => {
    httpMock.verify();
    localStorage.clear();
  });

  it('creates an ADK classroom run and stores pending initial prompt for streaming on mount', async () => {
    const runPromise = firstValueFrom(service.startClassroomRun(7, 'How many fish per tank?'));
    const req = httpMock.expectOne(`${environment.baseUrl}/api/v1/sessions`);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({
      scenario_id: 7,
      mode: 'classroom',
      orchestrator_backend: 'adk',
    });
    req.flush({
      id: 'run-123',
      user_id: 1,
      scenario_id: 7,
      mode: 'classroom',
      orchestrator_backend: 'adk',
      research_subject_id: 'subj_1',
      app_version: 'v1',
      prompt_template_version: 'p1',
      scenario_snapshot: {},
      resolved_llm_config: {},
      created_at: '2026-01-01T00:00:00Z',
    });

    expect(await runPromise).toBe('run-123');
    expect(service.loadedActiveRunId()).toBe('run-123');
    expect(service.consumePendingInitialPrompt()).toBe('How many fish per tank?');
    expect(service.consumePendingInitialPrompt()).toBeNull();
  });

  it('streams SSE deltas, final response, cached audio, and inline feedback without storing MP3 in localStorage', async () => {
    let capturedTurnId = '';
    sseSpy.postStream.and.callFake((_url, body) => {
      capturedTurnId = (body as { turn_id: string }).turn_id;
      const events: SseEvent[] = [
        { event: 'student_text_delta', data: { turn_id: capturedTurnId, delta: 'Four ' } },
        { event: 'student_text_delta', data: { turn_id: capturedTurnId, delta: 'tanks!' } },
        {
          event: 'student_response',
          data: {
            turn_id: capturedTurnId,
            student_id: 'student_1_ash',
            student_name: 'Ash',
            text: 'Four tanks!',
          },
        },
        {
          event: 'student_audio',
          data: {
            turn_id: capturedTurnId,
            mime_type: 'audio/mpeg',
            audio_base64: btoa('fake-mp3'),
          },
        },
        {
          event: 'inline_feedback',
          data: { turn_id: capturedTurnId, items: ['Great question!'] },
        },
        { event: 'done', data: { turn_id: capturedTurnId, status: 'completed', board_version: 0 } },
      ];
      return of(...events);
    });

    const runPromise = lastValueFrom(service.sendTurn('Explain?', null, 1));
    httpMock.expectOne(`${environment.baseUrl}/api/v1/sessions`).flush({
      id: 'run-sse',
      user_id: 1,
      scenario_id: 1,
      mode: 'classroom',
      orchestrator_backend: 'adk',
      research_subject_id: 'subj_1',
      app_version: 'v1',
      prompt_template_version: 'p1',
      scenario_snapshot: {},
      resolved_llm_config: {},
      created_at: '2026-01-01T00:00:00Z',
    });
    await runPromise;
    TestBed.flushEffects();

    const messages = service.loadedGraphMessages();
    expect(messages.length).toBe(2);
    expect(messages[1].student_name).toBe('Ash');
    expect(messages[1].content).toBe('Four tanks!');
    expect(messages[1].has_audio).toBeTrue();
    expect(audioService.hasAudio(capturedTurnId)).toBeTrue();
    expect(service.loadedInlineFeedback()).toEqual(['Great question!']);
    expect(service.loadedFeedbackStatus()).toBe('ready');

    // Sending a second turn preserves previous immediate feedback and appends new items
    sseSpy.postStream.and.callFake((_url, body) => {
      const turn2Id = (body as { turn_id: string }).turn_id;
      return of(
        {
          event: 'student_response',
          data: {
            turn_id: turn2Id,
            student_id: 'student_2_sage',
            student_name: 'Sage',
            text: 'Three fish per tank.',
          },
        },
        {
          event: 'inline_feedback',
          data: { turn_id: turn2Id, items: ['Nice follow-up probe!'] },
        },
        { event: 'done', data: { turn_id: turn2Id, status: 'completed', board_version: 0 } },
      );
    });
    await lastValueFrom(service.sendTurn('Can you say more?', null, 1));
    expect(service.loadedInlineFeedback()).toEqual(['Great question!', 'Nice follow-up probe!']);

    const persisted = localStorage.getItem('chat_graph_messages') ?? '';
    expect(persisted).not.toContain('audio_base64');
  });

  it('removes blocked turn messages and records guardrail warning', async () => {
    sseSpy.postStream.and.callFake((_url, body) => {
      const turnId = (body as { turn_id: string }).turn_id;
      return of(
        { event: 'guardrail_blocked', data: { turn_id: turnId, message: 'Blocked by policy.' } },
        { event: 'done', data: { turn_id: turnId, status: 'blocked', board_version: 0 } },
      );
    });

    const p = lastValueFrom(service.sendTurn('Bad input', null, 1));
    httpMock.expectOne(`${environment.baseUrl}/api/v1/sessions`).flush({ id: 'run-blk' });
    await p;

    expect(service.loadedGraphMessages()).toEqual([]);
    expect(service.loadedWarnings()).toEqual(['Blocked by policy.']);
    expect(service.loadedFeedbackStatus()).toBe('failed');
  });

  it('commits streamed PCM audio chunks once on done without mutating messages per chunk', async () => {
    let capturedTurnId = '';
    const appendSpy = spyOn(audioService, 'appendPcmChunk').and.callThrough();
    const commitSpy = spyOn(audioService, 'commitPcmChunks').and.callThrough();
    sseSpy.postStream.and.callFake((_url, body) => {
      capturedTurnId = (body as { turn_id: string }).turn_id;
      return of(
        {
          event: 'student_text_delta',
          data: { turn_id: capturedTurnId, delta: 'Hi!', student_name: 'Ash' },
        },
        {
          event: 'student_audio_chunk',
          data: {
            turn_id: capturedTurnId,
            chunk_index: 0,
            sample_rate: 24000,
            audio_base64: btoa('\x01\x02\x03\x04'),
          },
        },
        {
          event: 'student_audio_chunk',
          data: {
            turn_id: capturedTurnId,
            chunk_index: 1,
            sample_rate: 24000,
            audio_base64: btoa('\x05\x06\x07\x08'),
          },
        },
        {
          event: 'student_response',
          data: {
            turn_id: capturedTurnId,
            student_id: 'student_1_ash',
            student_name: 'Ash',
            text: 'Hi!',
          },
        },
        { event: 'done', data: { turn_id: capturedTurnId, status: 'completed', tts_ttfa_ms: 55 } },
      );
    });

    const p = lastValueFrom(service.sendTurn('Hello?', null, 1));
    httpMock.expectOne(`${environment.baseUrl}/api/v1/sessions`).flush({ id: 'run-pcm' });
    await p;

    expect(appendSpy).toHaveBeenCalledTimes(2);
    expect(commitSpy).toHaveBeenCalled();
    expect(audioService.hasAudio(capturedTurnId)).toBeTrue();
    expect(service.loadedGraphMessages()[1].has_audio).toBeTrue();
  });

  it('streams audio turn via SSE, updates transcript, and clears placeholder on empty transcript/error', async () => {
    let capturedTurnId = '';
    sseSpy.postStream.and.callFake((_url, body) => {
      capturedTurnId = (body as { turn_id: string }).turn_id;
      expect((body as { audio_mime_type?: string }).audio_mime_type).toBe('audio/webm');
      return of(
        {
          event: 'utterance_transcribed',
          data: { turn_id: capturedTurnId, text: 'Sage, why parallel?', stt_ms: 45 },
        },
        {
          event: 'student_response',
          data: {
            turn_id: capturedTurnId,
            student_id: 'student_2_sage',
            student_name: 'Sage',
            text: 'Same slope!',
          },
        },
        { event: 'done', data: { turn_id: capturedTurnId, status: 'completed' } },
      );
    });

    const blob = new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/webm;codecs=opus' });
    const p = lastValueFrom(service.sendAudioTurn(blob, null, 1));
    const sessionReq = await waitForHttpRequest(httpMock, `${environment.baseUrl}/api/v1/sessions`);
    sessionReq.flush({ id: 'run-aud' });
    await p;

    expect(service.loadedTranscribedText()).toBe('Sage, why parallel?');
    expect(service.loadedGraphMessages()[0].content).toBe('Sage, why parallel?');
    expect(audioService.hasAudio(`user-${capturedTurnId}`)).toBeTrue();

    // Empty transcript clears "Transcribing..." placeholder instead of leaving it stuck
    sseSpy.postStream.and.callFake((_url, body) => {
      const tid = (body as { turn_id: string }).turn_id;
      return of(
        { event: 'utterance_transcribed', data: { turn_id: tid, text: '' } },
        { event: 'error', data: { turn_id: tid, message: 'Could not hear speech.' } },
        { event: 'done', data: { turn_id: tid, status: 'failed' } },
      );
    });
    const emptyP = lastValueFrom(service.sendAudioTurn(blob, null, 1));
    await emptyP;
    expect(service.loadedGraphMessages().some((m) => m.content === 'Transcribing...')).toBeFalse();
  });

  it('fetches server-side summary feedback on endSessionAndFetchSummary()', async () => {
    const startP = firstValueFrom(service.startClassroomRun(1));
    httpMock.expectOne(`${environment.baseUrl}/api/v1/sessions`).flush({ id: 'run-sum' });
    await startP;

    const summaryP = firstValueFrom(service.endSessionAndFetchSummary());
    const req = httpMock.expectOne(
      `${environment.baseUrl}/api/v1/sessions/run-sum/summary-feedback`,
    );
    expect(req.request.method).toBe('POST');
    req.flush({
      run_id: 'run-sum',
      summary_feedback: {
        lesson_summary: 'Great lesson!',
        key_moments: 'Good probing.',
        overall_feedback: 'Strong work.',
        your_strengths: 'Wait time.',
        areas_for_growth: 'Equity of voice.',
        next_steps: 'Pair share.',
        celebration: 'Well done!',
      },
    });

    const summary = await summaryP;
    expect(typeof summary === 'object' && summary.lesson_summary).toBe('Great lesson!');
  });
});
