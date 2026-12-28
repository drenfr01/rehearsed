import { TestBed } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { provideHttpClientTesting, HttpTestingController } from '@angular/common/http/testing';
import { LlmConfigService } from './llm-config.service';
import { AgentLlmConfig, LlmModel } from '../models/llm-config.model';
import { environment } from '../../../environments/environment';

describe('LlmConfigService', () => {
  let service: LlmConfigService;
  let httpTesting: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(withXhr()), provideHttpClientTesting()],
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

  describe('getLlmModels', () => {
    it('should GET /api/v1/llm-models', () => {
      const mockModels: LlmModel[] = [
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

      service.getLlmModels().subscribe((models) => {
        expect(models).toEqual(mockModels);
      });

      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-models`);
      expect(req.request.method).toBe('GET');
      req.flush(mockModels);
    });
  });

  describe('getAgentLlmConfigs', () => {
    it('should GET /api/v1/llm-config', () => {
      const mockConfigs: AgentLlmConfig[] = [
        {
          agent_type: 'student_agent',
          llm_model_id: 1,
          llm_model_name: 'gemini-helium',
          thinking_level: 'low',
        },
      ];

      service.getAgentLlmConfigs().subscribe((configs) => {
        expect(configs).toEqual(mockConfigs);
      });

      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/llm-config`);
      expect(req.request.method).toBe('GET');
      req.flush(mockConfigs);
    });
  });

  describe('updateAgentLlmConfig', () => {
    it('should POST /api/v1/llm-config with thinking_level', () => {
      const update = {
        agent_type: 'voice_ingress' as const,
        llm_model_id: 1,
        thinking_level: 'minimal' as const,
      };
      const mockResponse: AgentLlmConfig = {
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
