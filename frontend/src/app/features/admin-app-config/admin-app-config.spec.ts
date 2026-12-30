import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { environment } from '../../../environments/environment';
import { AdminAppConfig } from './admin-app-config';

describe('AdminAppConfig', () => {
  let component: AdminAppConfig;
  let fixture: ComponentFixture<AdminAppConfig>;
  let httpTesting: HttpTestingController;

  const classroomRoles = [
    'student_agent',
    'student_choice_agent',
    'voice_ingress',
    'inline_feedback',
    'summary_feedback',
  ];

  const mockModels = [
    {
      id: 1,
      name: 'gemini-helium',
      allowed_thinking_levels: ['minimal', 'low', 'medium', 'high'],
      allowed_agent_types: classroomRoles,
    },
    {
      id: 2,
      name: 'gemini-4-neon',
      allowed_thinking_levels: ['low', 'medium', 'high', 'xhigh'],
      allowed_agent_types: classroomRoles,
    },
    {
      id: 3,
      name: 'gemini-live-1',
      allowed_thinking_levels: ['minimal', 'low', 'medium', 'high'],
      allowed_agent_types: ['gemini_live'],
    },
    {
      id: 4,
      name: 'gemini-3.8-flash-lite-tts',
      allowed_thinking_levels: ['minimal'],
      allowed_agent_types: ['tts'],
    },
    {
      id: 5,
      name: 'gemini-3.8-flash-tts',
      allowed_thinking_levels: ['minimal'],
      allowed_agent_types: ['tts'],
    },
  ];

  const mockConfigs = [
    {
      agent_type: 'student_agent',
      llm_model_id: 1,
      llm_model_name: 'gemini-helium',
      thinking_level: 'low',
    },
    {
      agent_type: 'student_choice_agent',
      llm_model_id: 1,
      llm_model_name: 'gemini-helium',
      thinking_level: 'minimal',
    },
    {
      agent_type: 'voice_ingress',
      llm_model_id: 1,
      llm_model_name: 'gemini-helium',
      thinking_level: 'minimal',
    },
    {
      agent_type: 'inline_feedback',
      llm_model_id: 1,
      llm_model_name: 'gemini-helium',
      thinking_level: 'low',
    },
    {
      agent_type: 'summary_feedback',
      llm_model_id: 2,
      llm_model_name: 'gemini-4-neon',
      thinking_level: 'medium',
    },
    {
      agent_type: 'gemini_live',
      llm_model_id: 3,
      llm_model_name: 'gemini-live-1',
      thinking_level: 'minimal',
    },
    {
      agent_type: 'tts',
      llm_model_id: 4,
      llm_model_name: 'gemini-3.8-flash-lite-tts',
      thinking_level: 'minimal',
    },
  ];

  beforeEach(async () => {
    localStorage.clear();
    await TestBed.configureTestingModule({
      imports: [AdminAppConfig],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AdminAppConfig);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  async function flushInit(configs = mockConfigs) {
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-models`).flush(mockModels);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-config`).flush(configs);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load models and all 7 agent configs with role-scoped available models', async () => {
    await flushInit();
    expect(component.llmModels().length).toBe(5);
    expect(component.displayRows().length).toBe(7);
    expect(component.displayRows().map((r) => r.agent_type)).toEqual([
      'student_agent',
      'student_choice_agent',
      'voice_ingress',
      'inline_feedback',
      'summary_feedback',
      'gemini_live',
      'tts',
    ]);
    const liveRow = component.displayRows().find((r) => r.agent_type === 'gemini_live')!;
    expect(liveRow.availableModels.map((m) => m.name)).toEqual(['gemini-live-1']);
    expect(liveRow.allowedThinkingLevels).toEqual(['minimal', 'low', 'medium', 'high']);

    const ttsRow = component.displayRows().find((r) => r.agent_type === 'tts')!;
    expect(ttsRow.supportsThinking).toBeFalse();
    expect(ttsRow.availableModels.map((m) => m.name)).toEqual([
      'gemini-3.8-flash-lite-tts',
      'gemini-3.8-flash-tts',
    ]);
    const studentRow = component.displayRows().find((r) => r.agent_type === 'student_agent')!;
    expect(studentRow.availableModels.map((m) => m.name)).toEqual([
      'gemini-helium',
      'gemini-4-neon',
    ]);
    expect(component.isLoading()).toBeFalse();
  });

  it('should switch Classroom TTS between Flash Lite and Flash models', async () => {
    await flushInit();
    const ttsRow = component.displayRows().find((r) => r.agent_type === 'tts')!;
    component.onModelChange(ttsRow, 5);

    const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-config`);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({
      agent_type: 'tts',
      llm_model_id: 5,
      thinking_level: 'minimal',
    });
    req.flush({
      agent_type: 'tts',
      llm_model_id: 5,
      llm_model_name: 'gemini-3.8-flash-tts',
      thinking_level: 'minimal',
    });
    const updated = component.displayRows().find((r) => r.agent_type === 'tts')!;
    expect(updated.selectedModelId).toBe(5);
  });

  it('should persist thinking level change for gemini_live', async () => {
    await flushInit();
    const liveRow = component.displayRows().find((r) => r.agent_type === 'gemini_live')!;
    component.onThinkingLevelChange(liveRow, 'medium');

    const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-config`);
    expect(req.request.body).toEqual({
      agent_type: 'gemini_live',
      llm_model_id: 3,
      thinking_level: 'medium',
    });
    req.flush({
      agent_type: 'gemini_live',
      llm_model_id: 3,
      llm_model_name: 'gemini-live-1',
      thinking_level: 'medium',
    });
    const updatedRow = component.displayRows().find((r) => r.agent_type === 'gemini_live')!;
    expect(updatedRow.selectedThinkingLevel).toBe('medium');
  });

  it('should clamp thinking level when switching to a model that disallows minimal', async () => {
    await flushInit();
    const voiceRow = component.displayRows().find((r) => r.agent_type === 'voice_ingress')!;
    expect(voiceRow.selectedThinkingLevel).toBe('minimal');

    component.onModelChange(voiceRow, 2);

    const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-config`);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({
      agent_type: 'voice_ingress',
      llm_model_id: 2,
      thinking_level: 'low',
    });
    req.flush({
      agent_type: 'voice_ingress',
      llm_model_id: 2,
      llm_model_name: 'gemini-4-neon',
      thinking_level: 'low',
    });
    const updatedRow = component.displayRows().find((r) => r.agent_type === 'voice_ingress')!;
    expect(updatedRow.selectedModelId).toBe(2);
    expect(updatedRow.selectedThinkingLevel).toBe('low');
  });

  it('should persist thinking level change for the active model', async () => {
    await flushInit();
    const summaryRow = component.displayRows().find((r) => r.agent_type === 'summary_feedback')!;
    component.onThinkingLevelChange(summaryRow, 'xhigh');

    const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-config`);
    expect(req.request.body).toEqual({
      agent_type: 'summary_feedback',
      llm_model_id: 2,
      thinking_level: 'xhigh',
    });
    req.flush({
      agent_type: 'summary_feedback',
      llm_model_id: 2,
      llm_model_name: 'gemini-4-neon',
      thinking_level: 'xhigh',
    });
    const updatedRow = component.displayRows().find((r) => r.agent_type === 'summary_feedback')!;
    expect(updatedRow.selectedThinkingLevel).toBe('xhigh');
  });

  it('should expose allowedThinkingLevels via displayRows computed signal', async () => {
    await flushInit();
    const summaryDisplay = component
      .displayRows()
      .find((r) => r.agent_type === 'summary_feedback')!;
    expect(summaryDisplay.allowedThinkingLevels).toEqual(['low', 'medium', 'high', 'xhigh']);
    const voiceDisplay = component.displayRows().find((r) => r.agent_type === 'voice_ingress')!;
    expect(voiceDisplay.allowedThinkingLevels).toEqual(['minimal', 'low', 'medium', 'high']);
  });

  it('should roll back model and thinking level when update fails', async () => {
    await flushInit();
    const voiceRow = component.displayRows().find((r) => r.agent_type === 'voice_ingress')!;
    component.onModelChange(voiceRow, 2);

    const optimistic = component.displayRows().find((r) => r.agent_type === 'voice_ingress')!;
    expect(optimistic.selectedModelId).toBe(2);
    expect(optimistic.selectedThinkingLevel).toBe('low');

    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/llm-config`)
      .flush({ detail: 'Server error' }, { status: 500, statusText: 'Internal Server Error' });

    const rolledBack = component.displayRows().find((r) => r.agent_type === 'voice_ingress')!;
    expect(rolledBack.selectedModelId).toBe(1);
    expect(rolledBack.selectedThinkingLevel).toBe('minimal');
    expect(component.savingAgentTypes().size).toBe(0);
  });

  it('should roll back an initially unconfigured role when update fails', async () => {
    await flushInit(mockConfigs.filter((c) => c.agent_type !== 'voice_ingress'));
    const voiceRow = component.displayRows().find((r) => r.agent_type === 'voice_ingress')!;
    expect(voiceRow.selectedModelId).toBeNull();

    component.onModelChange(voiceRow, 2);
    expect(
      component.displayRows().find((r) => r.agent_type === 'voice_ingress')!.selectedModelId,
    ).toBe(2);

    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/llm-config`)
      .flush({ detail: 'Save failed' }, { status: 500, statusText: 'Server Error' });

    expect(
      component.displayRows().find((r) => r.agent_type === 'voice_ingress')!.selectedModelId,
    ).toBeNull();
  });

  it('should track savingAgentTypes independently for concurrent saves', async () => {
    await flushInit();
    const studentRow = component.displayRows().find((r) => r.agent_type === 'student_agent')!;
    const inlineRow = component.displayRows().find((r) => r.agent_type === 'inline_feedback')!;

    component.onModelChange(studentRow, 2);
    component.onModelChange(inlineRow, 2);

    expect(component.savingAgentTypes().has('student_agent')).toBeTrue();
    expect(component.savingAgentTypes().has('inline_feedback')).toBeTrue();

    const requests = httpTesting.match(`${environment.baseUrl}/api/v1/llm-config`);
    expect(requests.length).toBe(2);

    requests[0].flush({
      agent_type: 'student_agent',
      llm_model_id: 2,
      llm_model_name: 'gemini-4-neon',
      thinking_level: 'low',
    });
    expect(component.savingAgentTypes().has('student_agent')).toBeFalse();
    expect(component.savingAgentTypes().has('inline_feedback')).toBeTrue();

    requests[1].flush({
      agent_type: 'inline_feedback',
      llm_model_id: 2,
      llm_model_name: 'gemini-4-neon',
      thinking_level: 'low',
    });
    expect(component.savingAgentTypes().size).toBe(0);
  });

  it('should handle load error gracefully', async () => {
    fixture.detectChanges();
    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/llm-models`)
      .error(new ProgressEvent('error'));
    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/llm-config`)
      .flush({ detail: 'Offline' }, { status: 500, statusText: 'Server Error' });
    await fixture.whenStable();
    fixture.detectChanges();

    expect(component.isLoading()).toBeFalse();
    expect(component.llmModels()).toEqual([]);
    expect(component.displayRows()).toEqual([]);
  });
});
