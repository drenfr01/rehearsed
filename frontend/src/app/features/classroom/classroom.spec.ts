import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { AgentResponse, ScenarioWithOwnerResponse } from '@core/api';
import { FeedbackStatus, Message } from '@core/models/chat-graph.model';
import { ChatGraphService } from '@core/services/chat-graph.service';
import { ScenarioService } from '@core/services/scenario.service';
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

    chatGraphSpy = jasmine.createSpyObj<ChatGraphService>(
      'ChatGraphService',
      [
        'sendTurn',
        'endSessionAndFetchSummary',
        'consumePendingInitialPrompt',
        'sendLegacyAudioMessage',
      ],
      {
        loadedGraphMessages: messagesSignal.asReadonly(),
        loadedInlineFeedback: inlineFeedbackSignal.asReadonly(),
        loadedFeedbackStatus: feedbackStatusSignal.asReadonly(),
        loadedTranscribedText: signal('').asReadonly(),
        loadedWarnings: warningsSignal.asReadonly(),
        loadedIsStreaming: signal(false).asReadonly(),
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
      loadedCurrentScenario: signal<ScenarioWithOwnerResponse | null>(mockScenario).asReadonly(),
      createAgentsByScenarioResource: () => mockAgentsResource,
    };

    await TestBed.configureTestingModule({
      imports: [Classroom],
      providers: [
        { provide: ChatGraphService, useValue: chatGraphSpy },
        { provide: ScenarioService, useValue: scenarioStub },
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
});
