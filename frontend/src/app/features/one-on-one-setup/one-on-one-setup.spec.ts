import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { AgentResponse, ScenarioWithOwnerResponse } from '@core/api';
import { environment } from '../../../environments/environment';
import { OneOnOneSetup } from './one-on-one-setup';

describe('OneOnOneSetup', () => {
  let component: OneOnOneSetup;
  let fixture: ComponentFixture<OneOnOneSetup>;
  let httpTesting: HttpTestingController;

  beforeEach(async () => {
    localStorage.clear();
    await TestBed.configureTestingModule({
      imports: [OneOnOneSetup],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(OneOnOneSetup);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  async function flushInit(scenarios: ScenarioWithOwnerResponse[] = []) {
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/get-all`).flush(scenarios);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load scenarios on init', async () => {
    const scenarios: ScenarioWithOwnerResponse[] = [
      {
        id: 1,
        name: 'S1',
        description: 'd',
        overview: 'o',
        system_instructions: 'si',
        initial_prompt: 'ip',
        teaching_objectives: 'to',
      },
    ];
    await flushInit(scenarios);
    expect(component['scenarios']()).toEqual(scenarios);
  });

  it('should fetch agents reactively and reset selectedAgent when scenario changes', async () => {
    const scenario1: ScenarioWithOwnerResponse = {
      id: 1,
      name: 'S1',
      description: 'd',
      overview: 'o',
      system_instructions: 'si',
      initial_prompt: 'ip',
      teaching_objectives: 'to',
    };
    const scenario2: ScenarioWithOwnerResponse = { ...scenario1, id: 2, name: 'S2' };
    const agent1: AgentResponse = {
      id: 'a1',
      name: 'Maya',
      scenario_id: 1,
      agent_personality_id: 1,
      voice: 'Aoede',
      display_text_color: 'teal',
      objective: '',
      instructions: '',
      constraints: '',
      context: '',
      created_at: '2026-01-01T00:00:00Z',
    };

    await flushInit([scenario1, scenario2]);

    component.onScenarioChange(scenario1);
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/1/agents`).flush([agent1]);
    await fixture.whenStable();
    fixture.detectChanges();

    component.onAgentSelect(agent1);
    expect(component['selectedAgent']()).toEqual(agent1);

    component.onScenarioChange(scenario2);
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/2/agents`).flush([]);
    await fixture.whenStable();
    fixture.detectChanges();

    expect(component['selectedAgent']()).toBeNull();
  });

  describe('getAvatarUrl', () => {
    it('should return empty string when no avatar', async () => {
      await flushInit();
      expect(component.getAvatarUrl({ id: 'a1', name: 'A' } as AgentResponse)).toBe('');
    });

    it('should convert GCS URI', async () => {
      await flushInit();
      expect(component.getAvatarUrl({ avatar_gcs_uri: 'gs://b/p.png' } as AgentResponse)).toContain(
        'storage.cloud.google.com',
      );
    });

    it('should prepend / for non-GCS paths', async () => {
      await flushInit();
      expect(component.getAvatarUrl({ avatar_gcs_uri: 'img.png' } as AgentResponse)).toBe(
        '/img.png',
      );
    });
  });
});
