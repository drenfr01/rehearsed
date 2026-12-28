import { provideHttpClient, withXhr } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { of, throwError } from 'rxjs';
import { Scenario } from '../../core/models/scenario.model';
import { ChatGraphService } from '../../core/services/chat-graph.service';
import { ScenarioService } from '../../core/services/scenario.service';
import { ScenarioOverview } from './scenario-overview';

describe('ScenarioOverview', () => {
  let component: ScenarioOverview;
  let fixture: ComponentFixture<ScenarioOverview>;
  let chatGraphSpy: jasmine.SpyObj<ChatGraphService>;
  let scenarioServiceSpy: jasmine.SpyObj<ScenarioService>;
  let router: Router;

  const mockScenario: Scenario = {
    id: 7,
    name: 'Fish Tank',
    description: 'Division',
    overview: 'Overview',
    system_instructions: 'Sys',
    initial_prompt: 'How many fish?',
    teaching_objectives: 'Obj',
    created_at: new Date().toISOString(),
    owner_id: null,
    is_global: true,
  };

  beforeEach(async () => {
    localStorage.clear();
    chatGraphSpy = jasmine.createSpyObj<ChatGraphService>('ChatGraphService', [
      'startClassroomRun',
    ]);
    chatGraphSpy.startClassroomRun.and.returnValue(of('run-7'));

    scenarioServiceSpy = jasmine.createSpyObj<ScenarioService>(
      'ScenarioService',
      ['getAgentsByScenario'],
      { loadedCurrentScenario: signal(mockScenario) },
    );
    scenarioServiceSpy.getAgentsByScenario.and.returnValue(of([]));

    await TestBed.configureTestingModule({
      imports: [ScenarioOverview],
      providers: [
        provideHttpClient(withXhr()),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ChatGraphService, useValue: chatGraphSpy },
        { provide: ScenarioService, useValue: scenarioServiceSpy },
      ],
    }).compileComponents();

    router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.resolveTo(true);

    fixture = TestBed.createComponent(ScenarioOverview);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => localStorage.clear());

  it('starts an ADK classroom run and navigates to classroom on begin', () => {
    component.onBeginSimulation();

    expect(chatGraphSpy.startClassroomRun).toHaveBeenCalledWith(7, 'How many fish?');
    expect(router.navigate).toHaveBeenCalledWith(['/app/classroom']);
  });

  it('surfaces error when starting a classroom run fails', () => {
    chatGraphSpy.startClassroomRun.and.returnValue(throwError(() => new Error('start failed')));

    component.onBeginSimulation();

    expect(component['error']()).toBe('start failed');
    expect(component['isLoading']()).toBeFalse();
  });
});
