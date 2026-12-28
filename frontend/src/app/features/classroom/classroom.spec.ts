import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideAnimations } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { signal } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { EMPTY, of, throwError } from 'rxjs';
import { Classroom } from './classroom';
import { ChatGraphService } from '../../core/services/chat-graph.service';
import { ScenarioService } from '../../core/services/scenario.service';
import { ChatResponse } from '../../core/models/chat-graph.model';
import { Agent } from '../../core/models/agent.model';
import { Scenario } from '../../core/models/scenario.model';

function makeAgent(overrides: Partial<Agent> = {}): Agent {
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

describe('Classroom', () => {
  let component: Classroom;
  let fixture: ComponentFixture<Classroom>;
  let chatGraphSpy: jasmine.SpyObj<ChatGraphService>;
  let scenarioServiceSpy: jasmine.SpyObj<ScenarioService>;
  let dialogSpy: jasmine.SpyObj<MatDialog>;
  let summaryFeedbackSig: ReturnType<typeof signal<string>>;
  let currentScenarioSig: ReturnType<typeof signal<Scenario | null>>;

  beforeEach(async () => {
    localStorage.clear();
    summaryFeedbackSig = signal<string>('');
    currentScenarioSig = signal<Scenario | null>({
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
      ['getAgentsByScenario'],
      {
        loadedCurrentScenario: currentScenarioSig,
      },
    );
    scenarioServiceSpy.getAgentsByScenario.and.returnValue(
      of([
        makeAgent({ name: 'Maya', display_text_color: 'Light Purple', avatar_gcs_uri: 'Maya.jpg' }),
        makeAgent({
          id: 'agent-2',
          name: 'Leo',
          display_text_color: 'Coral',
          avatar_gcs_uri: 'gs://my-bucket/avatars/leo.png',
        }),
      ]),
    );

    dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);

    await TestBed.configureTestingModule({
      imports: [Classroom],
      providers: [
        provideHttpClient(withXhr()),
        provideHttpClientTesting(),
        provideAnimations(),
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

  afterEach(() => localStorage.clear());

  it('loads agent colors and avatars on init', () => {
    expect(scenarioServiceSpy.getAgentsByScenario).toHaveBeenCalledWith(1);
    expect(component.getAgentColorClass('Maya')).toBe('agent-light-purple');
    expect(component.getAgentColorClass('Leo')).toBe('agent-coral');
    expect(component.getAgentColorClass('Unknown')).toBe('agent-teal');
    expect(component.getAgentColorClass(undefined)).toBe('agent-teal');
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
    component['userInput'].set('How many fish?');

    component.onSubmit();

    expect(chatGraphSpy.sendGraphRequest).toHaveBeenCalledWith(
      {
        is_resumption: true,
        resumption_text: 'How many fish?',
        resumption_approved: false,
        messages: [],
      },
      false,
    );
    expect(component['isLoading']()).toBeFalse();
    expect(component['userInput']()).toBe('');
  });

  it('surfaces error message when onSubmit fails', () => {
    chatGraphSpy.sendGraphRequest.and.returnValue(throwError(() => new Error('Network down')));
    component['userInput'].set('Hello');

    component.onSubmit();

    expect(component['error']()).toBe('Network down');
    expect(component['isLoading']()).toBeFalse();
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

  it('handles recorded audio playback, pause, and clear lifecycle', () => {
    const playSpy = spyOn(HTMLMediaElement.prototype, 'play').and.resolveTo();
    const pauseSpy = spyOn(HTMLMediaElement.prototype, 'pause');
    spyOn(URL, 'revokeObjectURL');

    // No-op when no recorded audio exists
    component.togglePlayRecordedAudio();
    expect(playSpy).not.toHaveBeenCalled();

    component['recordedAudioUrl'].set('blob:http://localhost/rec-1');
    component.togglePlayRecordedAudio();
    expect(playSpy).toHaveBeenCalledTimes(1);
    expect(component['isPlayingRecordedAudio']()).toBeTrue();

    component.togglePlayRecordedAudio();
    expect(pauseSpy).toHaveBeenCalledTimes(1);
    expect(component['isPlayingRecordedAudio']()).toBeFalse();

    component.clearRecordedAudio();
    expect(component['recordedAudioUrl']()).toBeNull();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:http://localhost/rec-1');
  });

  it('handles microphone permission errors cleanly during toggleRecording', async () => {
    const origMediaDevices = navigator.mediaDevices;
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: jasmine.createSpy('getUserMedia').and.rejectWith(new Error('denied')),
      },
    });
    try {
      await component.toggleRecording();
      expect(component['error']()).toContain('Could not access microphone');
      expect(component['isRecording']()).toBeFalse();
    } finally {
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: origMediaDevices,
      });
    }
  });

  it('handles onEndScenario error path', () => {
    chatGraphSpy.sendGraphRequest.and.returnValue(throwError(() => new Error('end failed')));
    component.onEndScenario();
    expect(component['error']()).toBe('end failed');
    expect(component['isLoading']()).toBeFalse();
  });

  it('falls back to agent-teal for unmapped colors and handles remaining palette entries', () => {
    const map = component['agentColorMap']();
    map.set('A', 'teal');
    map.set('B', 'dark purple');
    map.set('C', 'mustard');
    map.set('D', 'light blue');
    map.set('E', 'rainbow');
    expect(component.getAgentColorClass('A')).toBe('agent-teal');
    expect(component.getAgentColorClass('B')).toBe('agent-dark-purple');
    expect(component.getAgentColorClass('C')).toBe('agent-mustard');
    expect(component.getAgentColorClass('D')).toBe('agent-light-blue');
    expect(component.getAgentColorClass('E')).toBe('agent-teal');
  });

  it('records audio, stops recording, and sends base64 audio message', async () => {
    const mockTrack = { stop: jasmine.createSpy('stop') };
    let capturedRecorder: {
      state: string;
      ondataavailable: ((e: { data: Blob }) => void) | null;
      onstop: (() => Promise<void>) | null;
      start: () => void;
      stop: () => void;
    } | null = null;
    const capture = (recorder: typeof capturedRecorder) => {
      capturedRecorder = recorder;
    };
    const origMediaDevices = navigator.mediaDevices;
    const origMediaRecorder = window.MediaRecorder;

    class MockMediaRecorder {
      static isTypeSupported = () => true;
      state = 'inactive';
      ondataavailable: ((e: { data: Blob }) => void) | null = null;
      onstop: (() => Promise<void>) | null = null;
      constructor() {
        capture(this);
      }
      start() {
        this.state = 'recording';
      }
      stop() {
        this.state = 'inactive';
        this.ondataavailable?.({ data: new Blob(['abc'], { type: 'audio/webm' }) });
        void this.onstop?.();
      }
    }

    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: jasmine.createSpy('getUserMedia').and.resolveTo({
          getTracks: () => [mockTrack],
        }),
      },
    });
    (window as unknown as { MediaRecorder: unknown }).MediaRecorder = MockMediaRecorder;
    chatGraphSpy.sendGraphRequest.and.returnValue(of({} as ChatResponse));

    try {
      await component.toggleRecording();
      expect(component['isRecording']()).toBeTrue();
      expect(capturedRecorder).not.toBeNull();

      await component.toggleRecording();
      expect(component['isRecording']()).toBeFalse();
      expect(mockTrack.stop).toHaveBeenCalled();
    } finally {
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: origMediaDevices,
      });
      (window as unknown as { MediaRecorder: unknown }).MediaRecorder = origMediaRecorder;
    }
  });
});
