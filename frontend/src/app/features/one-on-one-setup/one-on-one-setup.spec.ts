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

  const scenario1: ScenarioWithOwnerResponse = {
    id: 1,
    name: 'S1',
    description: 'd',
    overview: 'o',
    system_instructions: 'si',
    initial_prompt: 'ip',
    teaching_objectives: 'to',
  };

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
    await flushInit([scenario1]);
    expect(component['scenarios']()).toEqual([scenario1]);
  });

  it('should show loading state while fetching agents and empty state when 0 students return', async () => {
    await flushInit([scenario1]);

    component.onScenarioChange(scenario1);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Loading students...');

    httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/1/agents`).flush([]);
    await fixture.whenStable();
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('No students found for this scenario');
    expect(fixture.nativeElement.textContent).not.toContain('Loading students...');
  });

  it('should fetch agents reactively and reset selectedAgent when scenario changes', async () => {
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
});
