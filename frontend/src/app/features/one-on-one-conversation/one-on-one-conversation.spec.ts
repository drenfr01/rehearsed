import { TestBed } from '@angular/core/testing';
import { HttpResourceRef, provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter, ActivatedRoute, Router } from '@angular/router';
import { signal } from '@angular/core';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { of } from 'rxjs';
import { AgentResponse } from '@core/api';
import { GeminiLiveService, TranscriptEntry } from '@core/services/gemini-live.service';
import { ScenarioService } from '@core/services/scenario.service';
import { OneOnOneConversation } from './one-on-one-conversation';

function createFixture(queryParams: Record<string, string>) {
  const transcriptSig = signal<TranscriptEntry[]>([]);
  const isRecordingSig = signal(false);
  const connectionStateSig = signal<'disconnected' | 'connecting' | 'connected' | 'error'>(
    'disconnected',
  );
  const errorSig = signal('');

  const geminiSpy = jasmine.createSpyObj<GeminiLiveService>(
    'GeminiLiveService',
    [
      'connect',
      'disconnect',
      'startRecording',
      'stopRecording',
      'sendText',
      'generateSummaryFeedback',
    ],
    {
      transcript: transcriptSig,
      isRecording: isRecordingSig,
      connectionState: connectionStateSig,
      error: errorSig,
    },
  );
  geminiSpy.connect.and.resolveTo();
  geminiSpy.generateSummaryFeedback.and.resolveTo('Great 1-on-1!');

  const agent: AgentResponse = {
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

  const agentsValue = signal<AgentResponse[]>([agent]);
  const fakeAgentsResource = {
    value: agentsValue,
    status: signal('resolved'),
    error: signal(undefined),
    isLoading: signal(false),
    hasValue: () => true,
    reload: () => true,
  } as unknown as HttpResourceRef<AgentResponse[]>;

  const scenarioSpy = jasmine.createSpyObj<ScenarioService>(
    'ScenarioService',
    ['createAgentsByScenarioResource'],
    {
      loadedCurrentScenario: signal(null),
    },
  );
  scenarioSpy.createAgentsByScenarioResource.and.returnValue(fakeAgentsResource);

  const dialogSpy = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);
  dialogSpy.open.and.returnValue({
    afterClosed: () => of(undefined),
  } as MatDialogRef<unknown>);

  TestBed.configureTestingModule({
    imports: [OneOnOneConversation],
    providers: [
      provideHttpClient(),
      provideHttpClientTesting(),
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
    connectionStateSig,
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

  it('sends text on Enter key, ignoring Shift+Enter and blank input', () => {
    const { fixture, geminiSpy, connectionStateSig } = createFixture({
      scenarioId: '1',
      agentId: 'agent-1',
    });
    connectionStateSig.set('connected');
    fixture.detectChanges();

    const input = fixture.nativeElement.querySelector('input') as HTMLInputElement;
    const setValue = (val: string) => {
      input.value = val;
      input.dispatchEvent(new Event('input'));
      fixture.detectChanges();
    };

    setValue('   ');
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true }));
    expect(geminiSpy.sendText).not.toHaveBeenCalled();

    setValue('Tell me your thinking');
    const enterEv = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true });
    input.dispatchEvent(enterEv);
    fixture.detectChanges();
    expect(enterEv.defaultPrevented).toBeTrue();
    expect(geminiSpy.sendText).toHaveBeenCalledWith('Tell me your thinking');
    expect(input.value).toBe('');

    setValue('Draft');
    input.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, cancelable: true }),
    );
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
    expect(geminiSpy.generateSummaryFeedback).toHaveBeenCalledWith(1);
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
