import { ApplicationInitStatus } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideHttpClient, withInterceptors, withXhr } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { provideHeyApiClient } from '../api/client/client.gen';
import { client } from '../api/client.gen';
import {
  llmModelsGetLlmModels,
  sessionsListSimulationSessions,
  type LlmModelResponse,
} from '../api';
import { bearerTokenInterceptor } from '../../app.config';
import { environment } from '../../../environments/environment';

async function flushMicrotasks(): Promise<void> {
  await Promise.resolve();
  await Promise.resolve();
}

describe('Hey API generated Angular client', () => {
  let httpTesting: HttpTestingController;

  beforeEach(async () => {
    localStorage.clear();
    client.setConfig({ baseUrl: environment.baseUrl, httpClient: undefined });
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(withXhr(), withInterceptors([bearerTokenInterceptor])),
        provideHttpClientTesting(),
        provideHeyApiClient(client),
      ],
    });
    await TestBed.inject(ApplicationInitStatus).donePromise;
    httpTesting = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  it('attaches Bearer token via interceptor and returns typed LLM models', async () => {
    localStorage.setItem('token', 'hey-api-token');

    const promise = TestBed.runInInjectionContext(() => llmModelsGetLlmModels());
    await flushMicrotasks();

    const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-models`);
    expect(req.request.method).toBe('GET');
    expect(req.request.headers.get('Authorization')).toBe('Bearer hey-api-token');

    const mockModels: LlmModelResponse[] = [
      {
        id: 1,
        name: 'gemini-helium',
        allowed_thinking_levels: ['minimal', 'low', 'medium', 'high'],
      },
    ];
    req.flush(mockModels);

    const result = await promise;
    expect(result.data).toEqual(mockModels);
  });

  it('supports generated simulation sessions endpoint with Bearer auth', async () => {
    localStorage.setItem('token', 'sess-token');

    const promise = TestBed.runInInjectionContext(() => sessionsListSimulationSessions());
    await flushMicrotasks();

    const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/sessions`);
    expect(req.request.method).toBe('GET');
    expect(req.request.headers.get('Authorization')).toBe('Bearer sess-token');
    req.flush([]);

    const result = await promise;
    expect(result.data).toEqual([]);
  });
});
