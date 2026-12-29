import { ApplicationRef, signal } from '@angular/core';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { AgentResponse, ScenarioWithOwnerResponse } from '@core/api';
import { environment } from '../../../environments/environment';
import { ScenarioService } from './scenario.service';

describe('ScenarioService', () => {
  let service: ScenarioService;
  let httpTesting: HttpTestingController;

  const mockScenario: ScenarioWithOwnerResponse = {
    id: 1,
    name: 'Test Scenario',
    description: 'A test scenario',
    overview: 'Overview',
    system_instructions: 'Instructions',
    initial_prompt: 'Hello class',
    teaching_objectives: 'Teach something',
  };

  beforeEach(() => {
    localStorage.clear();
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(ScenarioService);
    httpTesting = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  it('should be created', () => {
    expect(service).toBeTruthy();
  });

  it('should start with null current scenario when nothing stored', () => {
    expect(service.loadedCurrentScenario()).toBeNull();
  });

  describe('createScenariosResource', () => {
    it('should fetch scenarios reactively from /scenario/get-all', async () => {
      const mockScenarios = [mockScenario];

      const resource = TestBed.runInInjectionContext(() => service.createScenariosResource());
      TestBed.tick();

      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/get-all`);
      expect(req.request.method).toBe('GET');
      req.flush(mockScenarios);
      await TestBed.inject(ApplicationRef).whenStable();

      expect(resource.value()).toEqual(mockScenarios);
    });
  });

  describe('createAgentsByScenarioResource', () => {
    it('should stay idle when scenarioId is null and fetch reactively on id changes', async () => {
      const scenarioId = signal<number | null>(null);
      const mockAgents: AgentResponse[] = [
        {
          id: 'a1',
          name: 'Agent1',
          scenario_id: 1,
          agent_personality_id: 1,
          voice: 'Aoede',
          display_text_color: 'teal',
          objective: '',
          instructions: '',
          constraints: '',
          context: '',
          created_at: '2026-01-01T00:00:00Z',
        },
      ];

      const resource = TestBed.runInInjectionContext(() =>
        service.createAgentsByScenarioResource(scenarioId),
      );
      TestBed.tick();
      httpTesting.expectNone(`${environment.baseUrl}/api/v1/scenario/1/agents`);
      expect(resource.value()).toEqual([]);

      scenarioId.set(1);
      TestBed.tick();

      const req1 = httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/1/agents`);
      expect(req1.request.method).toBe('GET');
      req1.flush(mockAgents);
      await TestBed.inject(ApplicationRef).whenStable();
      expect(resource.value()).toEqual(mockAgents);

      scenarioId.set(2);
      TestBed.tick();

      const req2 = httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/2/agents`);
      expect(req2.request.method).toBe('GET');
      req2.flush([]);
      await TestBed.inject(ApplicationRef).whenStable();
      expect(resource.value()).toEqual([]);
    });
  });

  describe('setCurrentScenario', () => {
    it('should POST to set-current-by-id and update signal', () => {
      service.setCurrentScenario(1).subscribe((scenario) => {
        expect(scenario).toEqual(mockScenario);
      });

      const req = httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/set-current-by-id`);
      expect(req.request.method).toBe('POST');
      expect(req.request.body).toEqual({ scenario_id: 1 });
      req.flush(mockScenario);

      expect(service.loadedCurrentScenario()).toEqual(mockScenario);
    });
  });

  describe('localStorage persistence', () => {
    it('should load current scenario from localStorage', () => {
      localStorage.setItem('rehearsed_current_scenario', JSON.stringify(mockScenario));

      TestBed.resetTestingModule();
      TestBed.configureTestingModule({
        providers: [provideHttpClient(), provideHttpClientTesting()],
      });
      const freshService = TestBed.inject(ScenarioService);

      expect(freshService.loadedCurrentScenario()).toEqual(mockScenario);
    });

    it('should handle corrupted localStorage gracefully', () => {
      localStorage.setItem('rehearsed_current_scenario', 'bad-json');

      TestBed.resetTestingModule();
      TestBed.configureTestingModule({
        providers: [provideHttpClient(), provideHttpClientTesting()],
      });
      const freshService = TestBed.inject(ScenarioService);

      expect(freshService.loadedCurrentScenario()).toBeNull();
    });
  });
});
