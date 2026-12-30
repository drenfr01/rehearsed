import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter, ActivatedRoute, Router } from '@angular/router';
import { signal } from '@angular/core';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { of } from 'rxjs';
import { AgentResponse, ScenarioWithOwnerResponse } from '@core/api';
import { GeminiLiveService, TranscriptEntry } from '@core/services/gemini-live.service';
import { environment } from '../../../environments/environment';
import { OneOnOneConversation } from './one-on-one-conversation';

const sampleAgent: AgentResponse = {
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
      { provide: MatDialog, useValue: dialogSpy },
    ],
  });

  const httpTesting = TestBed.inject(HttpTestingController);
  const router = TestBed.inject(Router);
  spyOn(router, 'navigate').and.resolveTo(true);

  const fixture = TestBed.createComponent(OneOnOneConversation);
  fixture.detectChanges();

  async function flushAgents(agents: AgentResponse[] = [sampleAgent]) {
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/1/agents`).flush(agents);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  return {
    fixture,
    component: fixture.componentInstance,
    httpTesting,
    flushAgents,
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
    const { router, geminiSpy, httpTesting } = createFixture({});
    expect(router.navigate).toHaveBeenCalledWith(['/app/one-on-one-setup']);
    expect(geminiSpy.connect).not.toHaveBeenCalled();
    httpTesting.verify();
  });

  it('loads agent, connects on init, and computes avatar URL', async () => {
    const { component, geminiSpy, flushAgents, httpTesting } = createFixture({
      scenarioId: '1',
      agentId: 'agent-1',
    });
    await flushAgents();
    expect(geminiSpy.connect).toHaveBeenCalledWith(1, 'agent-1');
    expect(component['agentAvatarUrl']()).toBe('/Maya.jpg');
    httpTesting.verify();
  });

  it('toggles microphone recording and updates mic button state', async () => {
    const { fixture, component, geminiSpy, isRecordingSig, flushAgents, httpTesting } =
      createFixture({
        scenarioId: '1',
        agentId: 'agent-1',
      });
    await flushAgents();

    const micButton = fixture.nativeElement.querySelector('.mic-fab') as HTMLButtonElement;
    expect(micButton.classList.contains('recording')).toBeFalse();

    component.toggleMic();
    expect(geminiSpy.startRecording).toHaveBeenCalledTimes(1);

    isRecordingSig.set(true);
    fixture.detectChanges();
    expect(micButton.classList.contains('recording')).toBeTrue();

    component.toggleMic();
    expect(geminiSpy.stopRecording).toHaveBeenCalledTimes(1);
    httpTesting.verify();
  });

  it('sends text on Enter key, ignoring Shift+Enter and blank input', async () => {
    const { fixture, geminiSpy, connectionStateSig, flushAgents, httpTesting } = createFixture({
      scenarioId: '1',
      agentId: 'agent-1',
    });
    await flushAgents();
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
    httpTesting.verify();
  });

  it('navigates immediately when ending conversation with empty transcript', async () => {
    const { component, geminiSpy, router, flushAgents, httpTesting } = createFixture({
      scenarioId: '1',
      agentId: 'agent-1',
    });
    await flushAgents();

    await component.endConversation();
    expect(geminiSpy.disconnect).toHaveBeenCalled();
    expect(geminiSpy.generateSummaryFeedback).not.toHaveBeenCalled();
    expect(router.navigate).toHaveBeenCalledWith(['/app/one-on-one-setup']);
    httpTesting.verify();
  });

  it('generates feedback, opens dialog, and navigates on close', async () => {
    const { component, geminiSpy, dialogSpy, router, transcriptSig, flushAgents, httpTesting } =
      createFixture({
        scenarioId: '1',
        agentId: 'agent-1',
      });
    await flushAgents();
    transcriptSig.set([{ role: 'user', text: 'Hello', timestamp: new Date() }]);

    await component.endConversation();
    expect(geminiSpy.generateSummaryFeedback).toHaveBeenCalledWith();
    expect(dialogSpy.open).toHaveBeenCalled();
    expect(router.navigate).toHaveBeenCalledWith(['/app/one-on-one-setup']);
    httpTesting.verify();
  });

  it('navigates cleanly if summary feedback request fails', async () => {
    const { component, geminiSpy, router, transcriptSig, flushAgents, httpTesting } = createFixture(
      {
        scenarioId: '1',
        agentId: 'agent-1',
      },
    );
    await flushAgents();
    transcriptSig.set([{ role: 'user', text: 'Hello', timestamp: new Date() }]);
    geminiSpy.generateSummaryFeedback.and.rejectWith(new Error('fail'));

    await component.endConversation();
    expect(router.navigate).toHaveBeenCalledWith(['/app/one-on-one-setup']);
    httpTesting.verify();
  });

  it('places chat pane and whiteboard side by side without clipping voice controls', async () => {
    const { fixture, flushAgents, httpTesting } = createFixture({
      scenarioId: '1',
      agentId: 'agent-1',
    });
    const wbScenario: ScenarioWithOwnerResponse = {
      id: 1,
      name: 'Fish Tank',
      description: 'Equal groups',
      overview: 'Overview',
      system_instructions: 'Instructions',
      initial_prompt: 'Hi',
      teaching_objectives: 'Obj',
      created_at: new Date().toISOString(),
      owner_id: null,
      is_global: true,
      whiteboard_enabled: true,
    };
    fixture.componentInstance['scenario'].set(wbScenario);

    await flushAgents();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/sessions/live-run-1/whiteboard`).flush({
      run_id: 'live-run-1',
      board_version: 0,
      elements: [],
      freehand_strokes: [],
      narrated_board: 'Board is empty.',
    });
    await fixture.whenStable();
    fixture.detectChanges();

    const root = fixture.nativeElement as HTMLElement;
    const container = root.querySelector('.conversation-container') as HTMLElement;
    const card = root.querySelector('.conversation-card') as HTMLElement;
    container.style.width = '1400px';
    card.style.flexShrink = '0';
    card.style.maxWidth = 'none';
    card.style.width = '1360px';
    card.style.height = '760px';
    card.style.animation = 'none';
    fixture.detectChanges();

    const body = root.querySelector('.conversation-body') as HTMLElement;
    const chatPane = root.querySelector('.chat-pane') as HTMLElement;
    const whiteboardPane = root.querySelector('.whiteboard-pane') as HTMLElement;
    const voiceControl = root.querySelector('.voice-control-area') as HTMLElement;
    const stageHost = root.querySelector('[data-testid="whiteboard-stage"]') as HTMLElement;
    const stageFrame = root.querySelector('.stage-frame') as HTMLElement;

    expect(card.classList.contains('has-whiteboard')).toBeTrue();
    expect(body?.classList.contains('with-whiteboard')).toBeTrue();
    expect(chatPane).not.toBeNull();
    expect(whiteboardPane).not.toBeNull();

    const cardRect = card.getBoundingClientRect();
    const chatRect = chatPane.getBoundingClientRect();
    const wbRect = whiteboardPane.getBoundingClientRect();
    const voiceRect = voiceControl.getBoundingClientRect();
    const stageRect = stageHost.getBoundingClientRect();
    const frameRect = stageFrame.getBoundingClientRect();

    expect(Math.abs(wbRect.top - chatRect.top)).toBeLessThanOrEqual(2);
    expect(wbRect.left).toBeGreaterThanOrEqual(chatRect.right - 2);
    expect(wbRect.right).toBeLessThanOrEqual(cardRect.right + 2);
    expect(voiceRect.bottom).toBeLessThanOrEqual(cardRect.bottom + 2);
    expect(stageRect.width).toBeLessThanOrEqual(frameRect.width + 1);
    httpTesting.verify();
  });

  it('requests image/jpeg snapshots when scheduling Live whiteboard sync', async () => {
    const { fixture, component, geminiSpy, flushAgents, httpTesting } = createFixture({
      scenarioId: '1',
      agentId: 'agent-1',
    });
    const wbScenario: ScenarioWithOwnerResponse = {
      id: 1,
      name: 'Fish Tank',
      description: 'Equal groups',
      overview: 'Overview',
      system_instructions: 'Instructions',
      initial_prompt: 'Hi',
      teaching_objectives: 'Obj',
      created_at: new Date().toISOString(),
      owner_id: null,
      is_global: true,
      whiteboard_enabled: true,
    };
    component['scenario'].set(wbScenario);

    await flushAgents();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/sessions/live-run-1/whiteboard`).flush({
      run_id: 'live-run-1',
      board_version: 0,
      elements: [],
      freehand_strokes: [],
      narrated_board: 'Board is empty.',
    });
    await fixture.whenStable();
    fixture.detectChanges();

    const wbComp = component['whiteboardRef']();
    expect(wbComp).toBeTruthy();
    const captureSpy = spyOn(wbComp!, 'captureSnapshot').and.returnValue({
      base64: 'YWJj',
      mimeType: 'image/jpeg',
    });

    component['onBoardMutated']();
    expect(geminiSpy.scheduleWhiteboardSync).toHaveBeenCalledTimes(1);
    const captureFn = geminiSpy.scheduleWhiteboardSync.calls.mostRecent().args[0];
    expect(captureFn()).toEqual({ base64: 'YWJj', mimeType: 'image/jpeg' });
    expect(captureSpy).toHaveBeenCalledWith('image/jpeg');
    httpTesting.verify();
  });
});
