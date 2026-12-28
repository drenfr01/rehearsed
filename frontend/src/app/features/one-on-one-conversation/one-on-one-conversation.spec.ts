import { TestBed } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter, ActivatedRoute, Router } from '@angular/router';
import { provideAnimations } from '@angular/platform-browser/animations';
import { signal } from '@angular/core';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { of } from 'rxjs';
import { OneOnOneConversation } from './one-on-one-conversation';
import { GeminiLiveService, TranscriptEntry } from '../../core/services/gemini-live.service';
import { ScenarioService } from '../../core/services/scenario.service';
import { Agent } from '../../core/models/agent.model';

function createFixture(queryParams: Record<string, string>) {
  const transcriptSig = signal<TranscriptEntry[]>([]);
  const isRecordingSig = signal(false);
  const connectionStateSig = signal<'disconnected' | 'connecting' | 'connected' | 'error'>(
    'disconnected',
  );
  const errorSig = signal('');
  const runIdSig = signal<string | null>('live-run-1');

  const geminiSpy = jasmine.createSpyObj<GeminiLiveService>(
    'GeminiLiveService',
    [
      'connect',
      'disconnect',
      'startRecording',
      'stopRecording',
      'sendText',
      'generateSummaryFeedback',
      'scheduleWhiteboardSync',
      'flushWhiteboardSync',
    ],
    {
      transcript: transcriptSig,
      isRecording: isRecordingSig,
      connectionState: connectionStateSig,
      error: errorSig,
      runId: runIdSig,
    },
  );
  geminiSpy.connect.and.resolveTo();
  geminiSpy.generateSummaryFeedback.and.resolveTo('Great 1-on-1!');

  const agent: Agent = {
    id: 'agent-1',
    name: 'Maya',
    scenario_id: 1,
    agent_personality_id: 1,
    voice: 'Aoede',
    display_text_color: 'teal',
    avatar_gcs_uri: 'Maya.jpg',
    objective: 'obj',
    instructions: 'inst',
    constraints: 'cons',
    context: 'ctx',
    created_at: new Date().toISOString(),
    owner_id: null,
    is_global: true,
  };

  const scenarioSpy = jasmine.createSpyObj<ScenarioService>(
    'ScenarioService',
    ['getAgentsByScenario'],
    {
      loadedCurrentScenario: signal(null),
    },
  );
  scenarioSpy.getAgentsByScenario.and.returnValue(of([agent]));

  const dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);
  dialogSpy.open.and.returnValue({
    afterClosed: () => of(undefined),
  } as MatDialogRef<unknown>);

  TestBed.configureTestingModule({
    imports: [OneOnOneConversation],
    providers: [
      provideHttpClient(withXhr()),
      provideHttpClientTesting(),
      provideAnimations(),
      provideRouter([]),
      { provide: ActivatedRoute, useValue: { snapshot: { queryParams } } },
      { provide: GeminiLiveService, useValue: geminiSpy },
      { provide: ScenarioService, useValue: scenarioSpy },
      { provide: MatDialog, useValue: dialogSpy },
    ],
  });

  const router = TestBed.inject(Router);
  spyOn(router, 'navigate').and.resolveTo(true);

  const fixture = TestBed.createComponent(OneOnOneConversation);
  fixture.detectChanges();
  return {
    fixture,
    component: fixture.componentInstance,
    geminiSpy,
    router,
    dialogSpy,
    transcriptSig,
    isRecordingSig,
  };
}

describe('OneOnOneConversation', () => {
  afterEach(() => localStorage.clear());

  it('redirects to setup when queryParams are missing', () => {
    const { router, geminiSpy } = createFixture({});
    expect(router.navigate).toHaveBeenCalledWith(['/app/one-on-one-setup']);
    expect(geminiSpy.connect).not.toHaveBeenCalled();
  });

  it('loads agent, connects on init, and formats avatar URL', () => {
    const { component, geminiSpy } = createFixture({ scenarioId: '1', agentId: 'agent-1' });
    expect(geminiSpy.connect).toHaveBeenCalledWith(1, 'agent-1');
    expect(component.getAgentAvatarUrl()).toBe('/Maya.jpg');
  });

  it('toggles microphone recording', () => {
    const { component, geminiSpy, isRecordingSig } = createFixture({
      scenarioId: '1',
      agentId: 'agent-1',
    });

    component.toggleMic();
    expect(geminiSpy.startRecording).toHaveBeenCalledTimes(1);

    isRecordingSig.set(true);
    component.toggleMic();
    expect(geminiSpy.stopRecording).toHaveBeenCalledTimes(1);
  });

  it('sends text on submit and Enter key, ignoring Shift+Enter and blank input', () => {
    const { component, geminiSpy } = createFixture({ scenarioId: '1', agentId: 'agent-1' });

    component['textInput'].set('   ');
    component.sendText();
    expect(geminiSpy.sendText).not.toHaveBeenCalled();

    component['textInput'].set('Tell me your thinking');
    const enterEv = new KeyboardEvent('keydown', { key: 'Enter' });
    spyOn(enterEv, 'preventDefault');
    component.onTextKeydown(enterEv);
    expect(enterEv.preventDefault).toHaveBeenCalled();
    expect(geminiSpy.sendText).toHaveBeenCalledWith('Tell me your thinking');
    expect(component['textInput']()).toBe('');

    component['textInput'].set('Draft');
    component.onTextKeydown(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true }));
    expect(geminiSpy.sendText).toHaveBeenCalledTimes(1);
  });

  it('navigates immediately when ending conversation with empty transcript', async () => {
    const { component, geminiSpy, router } = createFixture({
      scenarioId: '1',
      agentId: 'agent-1',
    });

    await component.endConversation();
    expect(geminiSpy.disconnect).toHaveBeenCalled();
    expect(geminiSpy.generateSummaryFeedback).not.toHaveBeenCalled();
    expect(router.navigate).toHaveBeenCalledWith(['/app/one-on-one-setup']);
  });

  it('generates feedback, opens dialog, and navigates on close', async () => {
    const { component, geminiSpy, dialogSpy, router, transcriptSig } = createFixture({
      scenarioId: '1',
      agentId: 'agent-1',
    });
    transcriptSig.set([{ role: 'user', text: 'Hello', timestamp: new Date() }]);

    await component.endConversation();
    expect(geminiSpy.generateSummaryFeedback).toHaveBeenCalledWith();
    expect(dialogSpy.open).toHaveBeenCalled();
    expect(router.navigate).toHaveBeenCalledWith(['/app/one-on-one-setup']);
  });

  it('navigates cleanly if summary feedback request fails', async () => {
    const { component, geminiSpy, router, transcriptSig } = createFixture({
      scenarioId: '1',
      agentId: 'agent-1',
    });
    transcriptSig.set([{ role: 'user', text: 'Hello', timestamp: new Date() }]);
    geminiSpy.generateSummaryFeedback.and.rejectWith(new Error('fail'));

    await component.endConversation();
    expect(router.navigate).toHaveBeenCalledWith(['/app/one-on-one-setup']);
  });
});
