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

  const mockModels = [
    {
      id: 1,
      name: 'gemini-helium',
      allowed_thinking_levels: ['minimal', 'low', 'medium', 'high'],
    },
    {
      id: 2,
      name: 'gemini-4-neon',
      allowed_thinking_levels: ['low', 'medium', 'high', 'xhigh'],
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

  async function flushInit() {
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-models`).flush(mockModels);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-config`).flush(mockConfigs);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load models and all 5 agent configs including voice_ingress', async () => {
    await flushInit();
    expect(component.llmModels().length).toBe(2);
    expect(component.agentRows().length).toBe(5);
    expect(component.agentRows().map((r) => r.agent_type)).toEqual([
      'student_agent',
      'student_choice_agent',
      'voice_ingress',
      'inline_feedback',
      'summary_feedback',
    ]);
    expect(component.isLoading()).toBeFalse();
  });

  it('should clamp thinking level when switching to a model that disallows minimal', async () => {
    await flushInit();
    const voiceRow = component.agentRows().find((r) => r.agent_type === 'voice_ingress')!;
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
    const updatedRow = component.agentRows().find((r) => r.agent_type === 'voice_ingress')!;
    expect(updatedRow.selectedModelId).toBe(2);
    expect(updatedRow.selectedThinkingLevel).toBe('low');
  });

  it('should persist thinking level change for the active model', async () => {
    await flushInit();
    const summaryRow = component.agentRows().find((r) => r.agent_type === 'summary_feedback')!;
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
    const updatedRow = component.agentRows().find((r) => r.agent_type === 'summary_feedback')!;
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
    const voiceRow = component.agentRows().find((r) => r.agent_type === 'voice_ingress')!;
    component.onModelChange(voiceRow, 2);

    const optimistic = component.agentRows().find((r) => r.agent_type === 'voice_ingress')!;
    expect(optimistic.selectedModelId).toBe(2);
    expect(optimistic.selectedThinkingLevel).toBe('low');

    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/llm-config`)
      .flush({ detail: 'Server error' }, { status: 500, statusText: 'Internal Server Error' });

    const rolledBack = component.agentRows().find((r) => r.agent_type === 'voice_ingress')!;
    expect(rolledBack.selectedModelId).toBe(1);
    expect(rolledBack.selectedThinkingLevel).toBe('minimal');
    expect(component.savingAgentType()).toBeNull();
  });

  it('should set savingAgentType during update', async () => {
    await flushInit();
    const row = component.agentRows()[0];
    component.onModelChange(row, 2);
    expect(component.savingAgentType()).toBe('student_agent');

    httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-config`).flush({
      agent_type: 'student_agent',
      llm_model_id: 2,
      llm_model_name: 'gemini-4-neon',
      thinking_level: 'low',
    });
    expect(component.savingAgentType()).toBeNull();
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
    expect(component.agentRows()).toEqual([]);
  });
});
