import { ApplicationRef } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { AgentLlmConfigResponse, AgentLlmConfigUpdateRequest, LlmModelResponse } from '@core/api';
import { environment } from '../../../environments/environment';
import { LlmConfigService } from './llm-config.service';

describe('LlmConfigService', () => {
  let service: LlmConfigService;
  let httpTesting: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(LlmConfigService);
    httpTesting = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpTesting.verify();
  });

  it('should be created', () => {
    expect(service).toBeTruthy();
  });

  describe('createLlmModelsResource', () => {
    it('should GET /api/v1/llm-models reactively', async () => {
      const mockModels: LlmModelResponse[] = [
        {
          id: 1,
          name: 'gemini-helium',
          allowed_thinking_levels: ['minimal', 'low', 'medium', 'high'],
          allowed_agent_types: [
            'student_agent',
            'student_choice_agent',
            'voice_ingress',
            'inline_feedback',
            'summary_feedback',
          ],
        },
        {
          id: 2,
          name: 'gemini-4-neon',
          allowed_thinking_levels: ['low', 'medium', 'high', 'xhigh'],
          allowed_agent_types: [
            'student_agent',
            'student_choice_agent',
            'voice_ingress',
            'inline_feedback',
            'summary_feedback',
          ],
        },
      ];

      const resource = TestBed.runInInjectionContext(() => service.createLlmModelsResource());
      TestBed.tick();

      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-models`);
      expect(req.request.method).toBe('GET');
      req.flush(mockModels);
      await TestBed.inject(ApplicationRef).whenStable();

      expect(resource.value()).toEqual(mockModels);
    });
  });

  describe('createAgentLlmConfigsResource', () => {
    it('should GET /api/v1/llm-config reactively', async () => {
      const mockConfigs: AgentLlmConfigResponse[] = [
        {
          agent_type: 'student_agent',
          llm_model_id: 1,
          llm_model_name: 'gemini-helium',
          thinking_level: 'low',
        },
      ];

      const resource = TestBed.runInInjectionContext(() => service.createAgentLlmConfigsResource());
      TestBed.tick();

      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-config`);
      expect(req.request.method).toBe('GET');
      req.flush(mockConfigs);
      await TestBed.inject(ApplicationRef).whenStable();

      expect(resource.value()).toEqual(mockConfigs);
    });
  });

  describe('updateAgentLlmConfig', () => {
    it('should POST /api/v1/llm-config with thinking_level', () => {
      const update: AgentLlmConfigUpdateRequest = {
        agent_type: 'voice_ingress',
        llm_model_id: 1,
        thinking_level: 'minimal',
      };
      const mockResponse: AgentLlmConfigResponse = {
        agent_type: 'voice_ingress',
        llm_model_id: 1,
        llm_model_name: 'gemini-helium',
        thinking_level: 'minimal',
      };

      service.updateAgentLlmConfig(update).subscribe((config) => {
        expect(config).toEqual(mockResponse);
      });

      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-config`);
      expect(req.request.method).toBe('POST');
      expect(req.request.body).toEqual(update);
      req.flush(mockResponse);
    });
  });
});
