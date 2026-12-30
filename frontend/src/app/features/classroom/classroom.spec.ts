import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { AgentResponse, ScenarioWithOwnerResponse } from '@core/api';
import { FeedbackStatus, Message } from '@core/models/chat-graph.model';
import { ChatGraphService } from '@core/services/chat-graph.service';
import { ClassroomAudioService } from '@core/services/classroom-audio.service';
import { ScenarioService } from '@core/services/scenario.service';
import { WhiteboardService } from '@core/services/whiteboard.service';
import { of } from 'rxjs';
import { Classroom } from './classroom';

describe('Classroom', () => {
  let fixture: ComponentFixture<Classroom>;
  let chatGraphSpy: jasmine.SpyObj<ChatGraphService>;
  let dialogSpy: jasmine.SpyObj<MatDialog>;
  let messagesSignal: ReturnType<typeof signal<Message[]>>;
  let inlineFeedbackSignal: ReturnType<typeof signal<string[]>>;
  let feedbackStatusSignal: ReturnType<typeof signal<FeedbackStatus | null>>;
  let warningsSignal: ReturnType<typeof signal<string[]>>;
  let scenarioSignal: ReturnType<typeof signal<ScenarioWithOwnerResponse | null>>;

  const mockScenario: ScenarioWithOwnerResponse = {
    id: 1,
    name: 'Fish Tank',
    description: 'Desc',
    overview: 'Overview',
    system_instructions: 'Sys',
    initial_prompt: 'Init',
    teaching_objectives: 'Obj',
    created_at: '2026-01-01T00:00:00Z',
    owner_id: null,
    is_global: true,
  };

  const mockAgent: AgentResponse = {
    id: 'student_1_maya',
    name: 'Maya',
    scenario_id: 1,
    agent_personality_id: 1,
    agent_personality: {
      id: 1,
      name: 'Curious',
      personality_description: 'Asks why',
      created_at: '2026-01-01T00:00:00Z',
      owner_id: null,
      is_global: true,
    },
    voice: 'Aoede',
    display_text_color: 'teal',
    avatar_gcs_uri: '',
    objective: 'Obj',
    instructions: 'Inst',
    constraints: 'Cons',
    context: 'Ctx',
    created_at: '2026-01-01T00:00:00Z',
    owner_id: null,
    is_global: true,
  };

  beforeEach(async () => {
    messagesSignal = signal<Message[]>([]);
    inlineFeedbackSignal = signal<string[]>([]);
    feedbackStatusSignal = signal<FeedbackStatus | null>(null);
    warningsSignal = signal<string[]>([]);
    scenarioSignal = signal<ScenarioWithOwnerResponse | null>(mockScenario);

    chatGraphSpy = jasmine.createSpyObj<ChatGraphService>(
      'ChatGraphService',
      ['sendTurn', 'endSessionAndFetchSummary', 'consumePendingInitialPrompt', 'sendAudioTurn'],
      {
        loadedGraphMessages: messagesSignal.asReadonly(),
        loadedInlineFeedback: inlineFeedbackSignal.asReadonly(),
        loadedFeedbackStatus: feedbackStatusSignal.asReadonly(),
        loadedTranscribedText: signal('').asReadonly(),
        loadedWarnings: warningsSignal.asReadonly(),
        loadedIsStreaming: signal(false).asReadonly(),
        loadedActiveRunId: signal<string | null>(null).asReadonly(),
      },
    );
    chatGraphSpy.consumePendingInitialPrompt.and.returnValue(null);
    chatGraphSpy.sendTurn.and.returnValue(of());

    dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);

    const mockAgentsResource = {
      value: signal<AgentResponse[]>([mockAgent]),
      isLoading: signal(false),
      error: signal<unknown>(undefined),
      hasValue: () => true,
      reload: () => true,
    };

    const scenarioStub = {
      loadedCurrentScenario: scenarioSignal.asReadonly(),
      createAgentsByScenarioResource: () => mockAgentsResource,
    };

    const whiteboardStub = {
      elements: signal([]).asReadonly(),
      freehandStrokes: signal([]).asReadonly(),
      focusedElementId: signal<string | null>(null).asReadonly(),
      viewState: signal({
        boardVersion: 0,
        narratedBoard: '',
        canUndo: false,
        canRedo: false,
        conflictNotice: '',
      }).asReadonly(),
      dispatch: jasmine.createSpy('dispatch'),
      reset: jasmine.createSpy('reset'),
      loadBoard: () => of(null),
      buildTurnPayload: () => undefined,
      downloadResearchExport: () => of(new Blob()),
    };

    await TestBed.configureTestingModule({
      imports: [Classroom],
      providers: [
        { provide: ChatGraphService, useValue: chatGraphSpy },
        { provide: ScenarioService, useValue: scenarioStub },
        { provide: WhiteboardService, useValue: whiteboardStub },
        { provide: MatDialog, useValue: dialogSpy },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(Classroom);
    fixture.detectChanges();
  });

  it('sends teacher turn via SSE when Submit is clicked', () => {
    const comp = fixture.componentInstance as unknown as {
      userInput: { set: (v: string) => void };
      onSubmit: () => void;
    };
    comp.userInput.set('Why 4 tanks?');
    comp.onSubmit();

    expect(chatGraphSpy.sendTurn).toHaveBeenCalledWith('Why 4 tanks?', null, 1);
  });

  it('shows Student... placeholder instead of Unknown while streaming before student_response arrives', () => {
    messagesSignal.set([{ role: 'assistant', content: 'Maybe...', turn_id: 't1' }]);
    fixture.detectChanges();

    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('Student...');
    expect(text).not.toContain('Unknown');
  });

  it('renders warnings and opens SessionFeedbackDialog on End', () => {
    warningsSignal.set(['Audio unavailable']);
    chatGraphSpy.endSessionAndFetchSummary.and.returnValue(of('Great lesson summary!'));
    fixture.detectChanges();

    expect((fixture.nativeElement as HTMLElement).textContent).toContain('Audio unavailable');

    (fixture.componentInstance as unknown as { onEndScenario: () => void }).onEndScenario();
    expect(chatGraphSpy.endSessionAndFetchSummary).toHaveBeenCalledTimes(1);
    expect(dialogSpy.open).toHaveBeenCalledTimes(1);
  });

  it('auto-scrolls classroom chat to bottom when a new student response appears', () => {
    const messagesEl = (fixture.nativeElement as HTMLElement).querySelector(
      '.messages-container',
    ) as HTMLElement;
    messagesEl.style.height = '80px';
    messagesEl.style.overflowY = 'auto';
    messagesEl.scrollTop = 0;

    messagesSignal.set([
      { role: 'user', content: 'Why 4 tanks?', turn_id: 't1' },
      { role: 'assistant', student_name: 'Maya', content: 'Because 12 / 3 = 4.', turn_id: 't1' },
      { role: 'user', content: 'Can you explain what the 3 means?', turn_id: 't2' },
      {
        role: 'assistant',
        student_name: 'Maya',
        content: 'There are 3 fish in each of the 4 tanks.',
        turn_id: 't2',
      },
    ]);
    fixture.detectChanges();

    expect(messagesEl.scrollHeight).toBeGreaterThan(messagesEl.clientHeight);
    expect(messagesEl.scrollTop).toBeGreaterThan(0);
    expect(messagesEl.scrollTop + messagesEl.clientHeight).toBeGreaterThanOrEqual(
      messagesEl.scrollHeight - 2,
    );
  });

  it('keeps prior immediate feedback visible while pending and auto-scrolls feedback downward', () => {
    const feedbackEl = (fixture.nativeElement as HTMLElement).querySelector(
      '.feedback-content',
    ) as HTMLElement;
    feedbackEl.style.height = '80px';
    feedbackEl.style.overflowY = 'auto';
    feedbackEl.scrollTop = 0;

    inlineFeedbackSignal.set([
      'Turn 1 feedback: Great open-ended question to launch the discussion.',
      'Turn 2 feedback: Nice follow-up asking Maya to connect 3 to fish per tank.',
    ]);
    feedbackStatusSignal.set('pending');
    fixture.detectChanges();

    const text = feedbackEl.textContent ?? '';
    expect(text).toContain('Turn 1 feedback');
    expect(text).toContain('Turn 2 feedback');
    expect(text).toContain('Generating feedback...');
    expect(feedbackEl.scrollHeight).toBeGreaterThan(feedbackEl.clientHeight);
    expect(feedbackEl.scrollTop).toBeGreaterThan(0);
    expect(feedbackEl.scrollTop + feedbackEl.clientHeight).toBeGreaterThanOrEqual(
      feedbackEl.scrollHeight - 2,
    );
  });

  it('renders recorded voice playback inline inside the teacher bubble instead of a separate Recorded Text box', () => {
    const audioService = TestBed.inject(ClassroomAudioService);
    audioService.cacheBlob(
      'user-t1',
      new Blob([new Uint8Array([1, 2, 3])], { type: 'audio/webm' }),
    );
    const toggleSpy = spyOn(audioService, 'togglePlay');

    messagesSignal.set([{ role: 'user', content: 'How did you know?', turn_id: 't1' }]);
    fixture.detectChanges();

    const root = fixture.nativeElement as HTMLElement;
    expect(root.querySelector('.recorded-audio-container')).toBeNull();
    const userPlayBtn = root.querySelector(
      '.user-bubble .inline-audio-button',
    ) as HTMLButtonElement;
    expect(userPlayBtn).not.toBeNull();

    userPlayBtn.click();
    expect(toggleSpy).toHaveBeenCalledWith('user-t1', undefined);
  });

  it('keeps messages, whiteboard, and immediate feedback on the same row without clipping', () => {
    const root = fixture.nativeElement as HTMLElement;
    const container = root.querySelector('.classroom-container') as HTMLElement;
    const card = root.querySelector('.classroom-card') as HTMLElement;
    container.style.width = '1400px';
    card.style.flexShrink = '0';
    card.style.maxWidth = 'none';
    card.style.width = '1360px';
    card.style.height = '760px';

    scenarioSignal.set({
      ...mockScenario,
      whiteboard_enabled: true,
      in_the_moment_feedback_enabled: true,
    });
    fixture.detectChanges();

    const layout = root.querySelector('.two-column-layout') as HTMLElement;
    const messagesCol = root.querySelector('.messages-column') as HTMLElement;
    const whiteboardCol = root.querySelector('.whiteboard-column') as HTMLElement;
    const feedbackCol = root.querySelector('.feedback-column') as HTMLElement;
    const stageHost = root.querySelector('[data-testid="whiteboard-stage"]') as HTMLElement;
    const stageFrame = root.querySelector('.stage-frame') as HTMLElement;

    expect(card.classList.contains('has-whiteboard')).toBeTrue();
    expect(layout.classList.contains('with-whiteboard')).toBeTrue();
    expect(layout.classList.contains('without-feedback')).toBeFalse();
    expect(whiteboardCol).not.toBeNull();
    expect(feedbackCol).not.toBeNull();

    const layoutRect = layout.getBoundingClientRect();
    feedbackCol.style.animation = 'none';
    whiteboardCol.style.animation = 'none';
    messagesCol.style.animation = 'none';
    const messagesRect = messagesCol.getBoundingClientRect();
    const whiteboardRect = whiteboardCol.getBoundingClientRect();
    const feedbackRect = feedbackCol.getBoundingClientRect();
    const stageRect = stageHost.getBoundingClientRect();
    const frameRect = stageFrame.getBoundingClientRect();

    // All three columns share the same top row inside the grid container
    expect(Math.abs(whiteboardRect.top - messagesRect.top)).toBeLessThanOrEqual(2);
    expect(Math.abs(feedbackRect.top - messagesRect.top)).toBeLessThanOrEqual(2);
    expect(feedbackRect.left).toBeGreaterThanOrEqual(whiteboardRect.right - 2);
    expect(feedbackRect.right).toBeLessThanOrEqual(layoutRect.right + 2);
    expect(feedbackRect.height).toBeGreaterThan(200);
    // Whiteboard stage fits inside its frame without horizontal clipping
    expect(whiteboardRect.width).toBeGreaterThan(360);
    expect(stageRect.width).toBeLessThanOrEqual(frameRect.width + 1);
  });

  it('toggles layout modifier classes when feedback is disabled with whiteboard enabled', () => {
    scenarioSignal.set({
      ...mockScenario,
      whiteboard_enabled: true,
      in_the_moment_feedback_enabled: false,
    });
    fixture.detectChanges();

    const root = fixture.nativeElement as HTMLElement;
    const layout = root.querySelector('.two-column-layout') as HTMLElement;
    expect(layout.classList.contains('with-whiteboard')).toBeTrue();
    expect(layout.classList.contains('without-feedback')).toBeTrue();
    expect(root.querySelector('.whiteboard-column')).not.toBeNull();
    expect(root.querySelector('.feedback-column')).toBeNull();
  });
});
