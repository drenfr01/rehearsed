import { provideHttpClient, withXhr } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { provideAnimations } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { EMPTY, of, throwError } from 'rxjs';
import { Agent } from '../../core/models/agent.model';
import { Scenario } from '../../core/models/scenario.model';
import { ChatGraphService } from '../../core/services/chat-graph.service';
import { PcmAudioPlayerService } from '../../core/services/pcm-audio-player.service';
import { ScenarioService } from '../../core/services/scenario.service';
import { SseClient } from '../../core/services/sse-client.service';
import { Classroom } from './classroom';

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
  let sseClientSpy: jasmine.SpyObj<SseClient>;
  let pcmPlayerSpy: jasmine.SpyObj<PcmAudioPlayerService>;
  let dialogSpy: jasmine.SpyObj<MatDialog>;
  let warningsSig: ReturnType<typeof signal<string[]>>;
  let currentScenarioSig: ReturnType<typeof signal<Scenario | null>>;

  beforeEach(async () => {
    localStorage.clear();
    warningsSig = signal<string[]>([]);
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
      ['sendTurn', 'endSessionAndFetchSummary', 'sendAudioTurn'],
      {
        loadedGraphMessages: signal([]),
        loadedInlineFeedback: signal([]),
        loadedFeedbackStatus: signal(null),
        loadedTranscribedText: signal(''),
        loadedWarnings: warningsSig,
        loadedIsStreaming: signal(false),
        loadedActiveRunId: signal<string | null>(null),
      },
    );
    chatGraphSpy.sendTurn.and.returnValue(EMPTY);
    chatGraphSpy.endSessionAndFetchSummary.and.returnValue(of('Strong questioning!'));
    chatGraphSpy.sendAudioTurn.and.returnValue(EMPTY);

    sseClientSpy = jasmine.createSpyObj<SseClient>('SseClient', ['unlockAudioPlayback']);
    pcmPlayerSpy = jasmine.createSpyObj<PcmAudioPlayerService>(
      'PcmAudioPlayerService',
      ['unlock', 'enqueueBase64Pcm', 'stop'],
      { isPlaying: signal(false) },
    );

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
        { provide: SseClient, useValue: sseClientSpy },
        { provide: PcmAudioPlayerService, useValue: pcmPlayerSpy },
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

  it('maps audio state helpers accurately for inline SSE audio', () => {
    expect(component.getAudioState({})).toBe('none');
    expect(component.hasAudioForMessage({})).toBeFalse();

    expect(component.getAudioState({ audio_base64: 'AAA=' })).toBe('ready');
    expect(component.hasAudioForMessage({ audio_base64: 'AAA=' })).toBeTrue();
    expect(component.getAudioIcon(0)).toBe('play_circle');
    expect(component.getAudioTooltip(0)).toBe('Play');
  });

  it('unlocks audio playback, submits teacher turn over SSE, and clears input', () => {
    chatGraphSpy.sendTurn.and.returnValue(of({ event: 'done', data: { status: 'completed' } }));
    component['userInput'].set('  How many fish?  ');

    component.onSubmit();

    expect(sseClientSpy.unlockAudioPlayback).toHaveBeenCalledTimes(1);
    expect(chatGraphSpy.sendTurn).toHaveBeenCalledWith('How many fish?', null, 1);
    expect(component['isLoading']()).toBeFalse();
    expect(component['userInput']()).toBe('');
  });

  it('surfaces error message when sendTurn fails', () => {
    chatGraphSpy.sendTurn.and.returnValue(throwError(() => new Error('Stream down')));
    component['userInput'].set('Hello');

    component.onSubmit();

    expect(component['error']()).toBe('Stream down');
    expect(component['isLoading']()).toBeFalse();
  });

  it('renders non-fatal warning banner with aria-live', () => {
    warningsSig.set(['Student audio could not be generated.']);
    fixture.detectChanges();

    const banner = fixture.nativeElement.querySelector('.warning-banner') as HTMLElement | null;
    expect(banner?.textContent).toContain('Student audio could not be generated.');
    expect(banner?.getAttribute('aria-live')).toBe('polite');
  });

  it('ends session via summary-feedback endpoint and opens dialog immediately', () => {
    chatGraphSpy.endSessionAndFetchSummary.and.returnValue(of('Strong questioning throughout!'));

    component.onEndScenario();

    expect(chatGraphSpy.endSessionAndFetchSummary).toHaveBeenCalledTimes(1);
    expect(dialogSpy.open).toHaveBeenCalledTimes(1);
    expect(component['isLoading']()).toBeFalse();
  });

  it('handles onEndScenario error path', () => {
    chatGraphSpy.endSessionAndFetchSummary.and.returnValue(
      throwError(() => new Error('end failed')),
    );
    component.onEndScenario();
    expect(component['error']()).toBe('end failed');
    expect(component['isLoading']()).toBeFalse();
  });

  it('plays and pauses inline base64 audio messages', async () => {
    const playSpy = spyOn(HTMLMediaElement.prototype, 'play').and.resolveTo();
    spyOn(HTMLMediaElement.prototype, 'pause');

    await component.togglePlayPauseForMessage(0, btoa('mp3-bytes'));
    expect(playSpy).toHaveBeenCalledTimes(1);
    expect(component.isMessagePlaying(0)).toBeTrue();

    await component.togglePlayPauseForMessage(0, btoa('mp3-bytes'));
    expect(component.isMessagePlaying(0)).toBeFalse();
  });

  it('replays PCM audio messages via shared PcmAudioPlayerService', async () => {
    await component.togglePlayPauseForMessage(0, 'QUJDRA==', 'audio/pcm', 24000);
    expect(pcmPlayerSpy.unlock).toHaveBeenCalledWith(24000);
    expect(pcmPlayerSpy.enqueueBase64Pcm).toHaveBeenCalledWith('QUJDRA==', 24000);
    expect(component.isMessagePlaying(0)).toBeTrue();
  });

  it('handles recorded audio playback, pause, and clear lifecycle', () => {
    const playSpy = spyOn(HTMLMediaElement.prototype, 'play').and.resolveTo();
    const pauseSpy = spyOn(HTMLMediaElement.prototype, 'pause');
    spyOn(URL, 'revokeObjectURL');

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
});
