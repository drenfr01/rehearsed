import { ApplicationRef } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import {
  HttpClient,
  httpResource,
  provideHttpClient,
  withInterceptors,
} from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import type { LlmModelResponse, SimulationSessionSummaryResponse, ThinkingLevel } from '../api';
import { bearerTokenInterceptor } from '../../app.config';
import { environment } from '../../../environments/environment';

describe('Hey API generated types with native Angular HTTP', () => {
  let http: HttpClient;
  let httpTesting: HttpTestingController;

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withInterceptors([bearerTokenInterceptor])),
        provideHttpClientTesting(),
      ],
    });
    http = TestBed.inject(HttpClient);
    httpTesting = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  it('types native HttpClient requests with generated DTO and enum types', () => {
    localStorage.setItem('token', 'types-token');

    const thinkingLevels: ThinkingLevel[] = ['minimal', 'low', 'medium', 'high'];
    const mockModels: LlmModelResponse[] = [
      {
        id: 1,
        name: 'gemini-helium',
        allowed_thinking_levels: thinkingLevels,
        allowed_agent_types: [
          'student_agent',
          'student_choice_agent',
          'voice_ingress',
          'inline_feedback',
          'summary_feedback',
        ],
      },
    ];

    let received: LlmModelResponse[] | undefined;
    http.get<LlmModelResponse[]>(`${environment.baseUrl}/api/v1/llm-models`).subscribe((models) => {
      received = models;
    });

    const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-models`);
    expect(req.request.method).toBe('GET');
    expect(req.request.headers.get('Authorization')).toBe('Bearer types-token');
    req.flush(mockModels);

    expect(received).toEqual(mockModels);
  });

  it('types native httpResource reads with generated session summary DTOs', async () => {
    localStorage.setItem('token', 'sess-token');

    const sessionsResource = TestBed.runInInjectionContext(() =>
      httpResource<SimulationSessionSummaryResponse[]>(
        () => `${environment.baseUrl}/api/v1/sessions`,
      ),
    );
    TestBed.tick();

    const mockSessions: SimulationSessionSummaryResponse[] = [
      {
        id: 'run-1',
        user_id: 42,
        scenario_id: 7,
        mode: 'classroom',
        orchestrator_backend: 'langgraph',
        research_subject_id: 'subj-abc',
        app_version: '0.1.0',
        prompt_template_version: 'v1',
        created_at: '2026-12-29T00:00:00Z',
      },
    ];

    const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/sessions`);
    expect(req.request.method).toBe('GET');
    expect(req.request.headers.get('Authorization')).toBe('Bearer sess-token');
    req.flush(mockSessions);
    await TestBed.inject(ApplicationRef).whenStable();

    expect(sessionsResource.value()).toEqual(mockSessions);
  });
});
