import { ComponentFixture, TestBed } from '@angular/core/testing';
import { HttpResourceRef, provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { signal } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { EMPTY, of, throwError } from 'rxjs';
import { AgentResponse, ScenarioWithOwnerResponse } from '@core/api';
import { ChatGraphService } from '@core/services/chat-graph.service';
import { ScenarioService } from '@core/services/scenario.service';
import { ChatResponse } from '@core/models/chat-graph.model';
import { Classroom } from './classroom';

function makeAgent(overrides: Partial<AgentResponse> = {}): AgentResponse {
  return {
    id: 'agent-1',
    name: 'Maya',
    scenario_id: 1,
    agent_personality_id: 1,
    voice: 'Aoede',
    display_text_color: 'Light Purple',
    avatar_gcs_uri: 'Maya.jpg',
    objective: 'Learn math',
    instructions: 'Speak concisely',
    constraints: 'Stay in character',
    context: 'Grade 8',
    created_at: new Date().toISOString(),
    owner_id: null,
    is_global: true,
    ...overrides,
  };
}

function makeFakeAgentsResource(agents: AgentResponse[]): HttpResourceRef<AgentResponse[]> {
  const value = signal(agents);
  return {
    value,
    status: signal('resolved'),
    error: signal(undefined),
    isLoading: signal(false),
    headers: signal(undefined),
    statusCode: signal(200),
    progress: signal(undefined),
    snapshot: signal({ status: 'resolved', value: agents }),
    hasValue: () => true,
    reload: () => true,
    set: (v: AgentResponse[]) => value.set(v),
    update: (fn: (v: AgentResponse[]) => AgentResponse[]) => value.update(fn),
    asReadonly: () => value.asReadonly(),
    destroy: () => undefined,
  } as unknown as HttpResourceRef<AgentResponse[]>;
}

interface RecordingStub {
  mockTrack: { stop: jasmine.Spy };
  waitForStop: () => Promise<void>;
  restore: () => void;
}

function stubRecordingBrowserApis(getUserMedia: jasmine.Spy): RecordingStub {
  const originalMediaDevices = navigator.mediaDevices;
  const originalMediaRecorder = window.MediaRecorder;
  const mockTrack = { stop: jasmine.createSpy('stop') };
  let stopPromise: Promise<void> = Promise.resolve();

  class MockMediaRecorder {
    static isTypeSupported = () => true;
    state = 'inactive';
    ondataavailable: ((e: { data: Blob }) => void) | null = null;
    onstop: (() => Promise<void>) | null = null;

    start() {
      this.state = 'recording';
    }

    stop() {
      this.state = 'inactive';
      this.ondataavailable?.({ data: new Blob(['abc'], { type: 'audio/webm' }) });
      stopPromise = this.onstop?.() ?? Promise.resolve();
    }
  }

  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: { getUserMedia },
  });
  (window as unknown as { MediaRecorder: unknown }).MediaRecorder = MockMediaRecorder;

  return {
    mockTrack,
    waitForStop: () => stopPromise,
    restore: () => {
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: originalMediaDevices,
      });
      (window as unknown as { MediaRecorder: unknown }).MediaRecorder = originalMediaRecorder;
    },
  };
}

describe('Classroom', () => {
  let component: Classroom;
  let fixture: ComponentFixture<Classroom>;
  let chatGraphSpy: jasmine.SpyObj<ChatGraphService>;
  let scenarioServiceSpy: jasmine.SpyObj<ScenarioService>;
  let dialogSpy: jasmine.SpyObj<MatDialog>;
  let summaryFeedbackSig: ReturnType<typeof signal<string>>;
  let currentScenarioSig: ReturnType<typeof signal<ScenarioWithOwnerResponse | null>>;
  let cleanups: Array<() => void>;

  function setTextareaValue(value: string) {
    const textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
    textarea.value = value;
    textarea.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  beforeEach(async () => {
    localStorage.clear();
    cleanups = [];
    summaryFeedbackSig = signal<string>('');
    currentScenarioSig = signal<ScenarioWithOwnerResponse | null>({
      id: 1,
      name: 'Fish Tank',
      description: 'desc',
      overview: 'overview',
      system_instructions: 'inst',
      initial_prompt: 'prompt',
      teaching_objectives: 'obj',
      created_at: new Date().toISOString(),
      owner_id: null,
      is_global: true,
    });

    chatGraphSpy = jasmine.createSpyObj<ChatGraphService>(
      'ChatGraphService',
      ['sendGraphRequest', 'ensureTtsAudio', 'getTtsStatus'],
      {
        loadedGraphMessages: signal([]),
        loadedInlineFeedback: signal([]),
        loadedFeedbackStatus: signal('idle' as never),
        loadedStudentResponses: signal([]),
        loadedTranscribedText: signal(''),
        loadedSummaryFeedback: summaryFeedbackSig,
      },
    );
    chatGraphSpy.sendGraphRequest.and.returnValue(EMPTY);
    chatGraphSpy.getTtsStatus.and.returnValue('pending');

    scenarioServiceSpy = jasmine.createSpyObj<ScenarioService>(
      'ScenarioService',
      ['createAgentsByScenarioResource'],
      {
        loadedCurrentScenario: currentScenarioSig,
      },
    );
    scenarioServiceSpy.createAgentsByScenarioResource.and.callFake((scenarioId) => {
      scenarioId();
      return makeFakeAgentsResource([
        makeAgent({ name: 'Maya', display_text_color: 'Light Purple', avatar_gcs_uri: 'Maya.jpg' }),
        makeAgent({
          id: 'agent-2',
          name: 'Leo',
          display_text_color: 'Coral',
          avatar_gcs_uri: 'gs://my-bucket/avatars/leo.png',
        }),
      ]);
    });

    dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);

    await TestBed.configureTestingModule({
      imports: [Classroom],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ChatGraphService, useValue: chatGraphSpy },
        { provide: ScenarioService, useValue: scenarioServiceSpy },
        { provide: MatDialog, useValue: dialogSpy },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(Classroom);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => {
    cleanups.forEach((fn) => fn());
    localStorage.clear();
  });

  it('loads agent colors and avatars on init', () => {
    expect(scenarioServiceSpy.createAgentsByScenarioResource).toHaveBeenCalled();
    expect(component.getAgentColorClass('Maya')).toBe('agent-light-purple');
    expect(component.getAgentColorClass('Leo')).toBe('agent-coral');
    expect(component.getAgentColorClass('Unknown')).toBe('agent-teal');
    expect(component.getAgentColorClass(undefined)).toBe('agent-teal');
  });

  it('maps remaining agent palette colors and falls back to agent-teal', () => {
    scenarioServiceSpy.createAgentsByScenarioResource.and.returnValue(
      makeFakeAgentsResource([
        makeAgent({ id: 'a1', name: 'A', display_text_color: 'teal' }),
        makeAgent({ id: 'a2', name: 'B', display_text_color: 'dark purple' }),
        makeAgent({ id: 'a3', name: 'C', display_text_color: 'mustard' }),
        makeAgent({ id: 'a4', name: 'D', display_text_color: 'light blue' }),
        makeAgent({ id: 'a5', name: 'E', display_text_color: 'rainbow' }),
      ]),
    );

    const paletteFixture = TestBed.createComponent(Classroom);
    const paletteComponent = paletteFixture.componentInstance;
    paletteFixture.detectChanges();

    expect(paletteComponent.getAgentColorClass('A')).toBe('agent-teal');
    expect(paletteComponent.getAgentColorClass('B')).toBe('agent-dark-purple');
    expect(paletteComponent.getAgentColorClass('C')).toBe('agent-mustard');
    expect(paletteComponent.getAgentColorClass('D')).toBe('agent-light-blue');
    expect(paletteComponent.getAgentColorClass('E')).toBe('agent-teal');
  });

  it('resolves student avatar URLs for public paths and GCS URIs', () => {
    expect(component.getStudentAvatarUrl('Maya')).toBe('/Maya.jpg');
    expect(component.getStudentAvatarUrl('Leo')).toContain('leo.png');
    expect(component.getStudentAvatarUrl('Unknown')).toBe('');
    expect(component.getStudentAvatarUrl(undefined)).toBe('');
  });

  it('maps audio state helpers accurately across ready, pending, failed, and none', () => {
    expect(component.getAudioState({})).toBe('none');
    expect(component.hasAudioForMessage({})).toBeFalse();

    expect(component.getAudioState({ audio_base64: 'AAA=' })).toBe('ready');
    expect(component.hasAudioForMessage({ audio_base64: 'AAA=' })).toBeTrue();
    expect(component.getAudioIcon(0, { audio_base64: 'AAA=' })).toBe('play_circle');
    expect(component.getAudioTooltip(0, { audio_base64: 'AAA=' })).toBe('Play');
    expect(component.isAudioButtonDisabled({ audio_base64: 'AAA=' })).toBeFalse();

    chatGraphSpy.getTtsStatus.and.returnValue('pending');
    expect(component.getAudioState({ audio_id: 'a1' })).toBe('pending');
    expect(component.isAudioButtonDisabled({ audio_id: 'a1' })).toBeTrue();
    expect(component.getAudioIcon(0, { audio_id: 'a1' })).toBe('hourglass_empty');
    expect(component.getAudioTooltip(0, { audio_id: 'a1' })).toBe('Generating audio...');

    chatGraphSpy.getTtsStatus.and.returnValue('failed');
    expect(component.getAudioIcon(0, { audio_id: 'a1' })).toBe('error_outline');
    expect(component.getAudioTooltip(0, { audio_id: 'a1' })).toBe(
      'Audio not ready. Click to retry.',
    );
  });

  it('submits teacher text turn and clears input on completion', () => {
    chatGraphSpy.sendGraphRequest.and.returnValue(of({} as ChatResponse));
    setTextareaValue('How many fish?');

    const submitButton = fixture.nativeElement.querySelector('.submit-button') as HTMLButtonElement;
    submitButton.click();
    fixture.detectChanges();

    expect(chatGraphSpy.sendGraphRequest).toHaveBeenCalledWith(
      {
        is_resumption: true,
        resumption_text: 'How many fish?',
        resumption_approved: false,
        messages: [],
      },
      false,
    );
    const textarea = fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
    expect(textarea.value).toBe('');
    expect(submitButton.disabled).toBeTrue();
  });

  it('surfaces error message in DOM when onSubmit fails', () => {
    chatGraphSpy.sendGraphRequest.and.returnValue(throwError(() => new Error('Network down')));
    setTextareaValue('Hello');

    const submitButton = fixture.nativeElement.querySelector('.submit-button') as HTMLButtonElement;
    submitButton.click();
    fixture.detectChanges();

    const errorEl = fixture.nativeElement.querySelector('.error-message') as HTMLElement;
    expect(errorEl?.textContent?.trim()).toBe('Network down');
  });

  it('ends scenario and opens feedback dialog when summary feedback arrives', () => {
    jasmine.clock().install();
    try {
      summaryFeedbackSig.set('Strong questioning throughout!');
      chatGraphSpy.sendGraphRequest.and.returnValue(of({} as ChatResponse));

      component.onEndScenario();
      expect(chatGraphSpy.sendGraphRequest).toHaveBeenCalledWith(
        jasmine.objectContaining({ resumption_text: 'goals achieved' }),
        false,
      );

      jasmine.clock().tick(500);
      expect(dialogSpy.open).toHaveBeenCalled();
    } finally {
      jasmine.clock().uninstall();
    }
  });

  it('handles audio URL creation and on-demand TTS polling in togglePlayPauseForMessage', async () => {
    chatGraphSpy.ensureTtsAudio.and.returnValue(of(btoa('mp3-bytes')));
    const playSpy = spyOn(HTMLMediaElement.prototype, 'play').and.resolveTo();
    spyOn(HTMLMediaElement.prototype, 'pause');

    await component.togglePlayPauseForMessage(0, undefined, 'audio-1');

    expect(chatGraphSpy.ensureTtsAudio).toHaveBeenCalledWith('audio-1');
    expect(playSpy).toHaveBeenCalledTimes(1);
    expect(component.isMessagePlaying(0)).toBeTrue();

    await component.togglePlayPauseForMessage(0, undefined, 'audio-1');
    expect(component.isMessagePlaying(0)).toBeFalse();
  });

  it('records audio, plays and clears it, and sends base64 audio message', async () => {
    const playSpy = spyOn(HTMLMediaElement.prototype, 'play').and.resolveTo();
    const pauseSpy = spyOn(HTMLMediaElement.prototype, 'pause');
    const revokeSpy = spyOn(URL, 'revokeObjectURL');
    const createUrlSpy = spyOn(URL, 'createObjectURL').and.returnValue('blob:http://localhost/rec');

    const getUserMedia = jasmine.createSpy('getUserMedia');
    const stub = stubRecordingBrowserApis(getUserMedia);
    getUserMedia.and.callFake(() => Promise.resolve({ getTracks: () => [stub.mockTrack] }));
    cleanups.push(stub.restore);
    chatGraphSpy.sendGraphRequest.and.returnValue(of({} as ChatResponse));

    // No-op when no recorded audio exists yet
    component.togglePlayRecordedAudio();
    expect(playSpy).not.toHaveBeenCalled();

    await component.toggleRecording();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.mic-button mat-icon')?.textContent?.trim()).toBe(
      'stop',
    );

    await component.toggleRecording();
    await stub.waitForStop();
    fixture.detectChanges();

    expect(stub.mockTrack.stop).toHaveBeenCalled();
    expect(createUrlSpy).toHaveBeenCalled();
    expect(chatGraphSpy.sendGraphRequest).toHaveBeenCalledWith(
      {
        is_resumption: true,
        resumption_text: '',
        resumption_approved: false,
        messages: [],
        audio_base64: btoa('abc'),
      },
      false,
    );

    component.togglePlayRecordedAudio();
    expect(playSpy).toHaveBeenCalledTimes(1);

    component.togglePlayRecordedAudio();
    expect(pauseSpy).toHaveBeenCalledTimes(1);

    component.clearRecordedAudio();
    expect(revokeSpy).toHaveBeenCalledWith('blob:http://localhost/rec');
  });

  it('stops tracks without creating a blob URL when destroyed mid-recording', async () => {
    const createUrlSpy = spyOn(URL, 'createObjectURL').and.returnValue('blob:http://localhost/rec');
    const getUserMedia = jasmine.createSpy('getUserMedia');
    const stub = stubRecordingBrowserApis(getUserMedia);
    getUserMedia.and.callFake(() => Promise.resolve({ getTracks: () => [stub.mockTrack] }));
    cleanups.push(stub.restore);

    await component.toggleRecording();
    fixture.detectChanges();

    fixture.destroy();
    await stub.waitForStop();

    expect(stub.mockTrack.stop).toHaveBeenCalled();
    expect(createUrlSpy).not.toHaveBeenCalled();
    expect(chatGraphSpy.sendGraphRequest).not.toHaveBeenCalled();
  });

  it('handles microphone permission errors cleanly during toggleRecording', async () => {
    const stub = stubRecordingBrowserApis(
      jasmine.createSpy('getUserMedia').and.rejectWith(new Error('denied')),
    );
    cleanups.push(stub.restore);

    await component.toggleRecording();
    fixture.detectChanges();

    const errorEl = fixture.nativeElement.querySelector('.error-message') as HTMLElement;
    expect(errorEl?.textContent).toContain('Could not access microphone');
  });

  it('surfaces error message in DOM on onEndScenario failure', () => {
    chatGraphSpy.sendGraphRequest.and.returnValue(throwError(() => new Error('end failed')));

    component.onEndScenario();
    fixture.detectChanges();

    const errorEl = fixture.nativeElement.querySelector('.error-message') as HTMLElement;
    expect(errorEl?.textContent?.trim()).toBe('end failed');
  });
});
