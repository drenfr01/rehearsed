import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { AgentResponse, ScenarioWithOwnerResponse } from '@core/api';
import { ChatGraphService } from '@core/services/chat-graph.service';
import { ScenarioService } from '@core/services/scenario.service';
import { of, throwError } from 'rxjs';
import { ScenarioOverview } from './scenario-overview';

describe('ScenarioOverview', () => {
  let fixture: ComponentFixture<ScenarioOverview>;
  let chatGraphSpy: jasmine.SpyObj<ChatGraphService>;
  let router: Router;

  const mockScenario: ScenarioWithOwnerResponse = {
    id: 4,
    name: 'Fish Tank',
    description: 'Equal groups',
    overview: 'Practice equal groups.',
    system_instructions: 'Sys',
    initial_prompt: 'How many fish?',
    teaching_objectives: 'Obj',
    created_at: '2026-01-01T00:00:00Z',
    owner_id: null,
    is_global: true,
  };

  beforeEach(async () => {
    chatGraphSpy = jasmine.createSpyObj<ChatGraphService>('ChatGraphService', [
      'startClassroomRun',
    ]);
    const mockAgentsResource = {
      value: signal<AgentResponse[]>([]),
      isLoading: signal(false),
      error: signal<unknown>(undefined),
      hasValue: () => true,
      reload: () => true,
    };
    const scenarioStub = {
      loadedCurrentScenario: signal<ScenarioWithOwnerResponse | null>(mockScenario).asReadonly(),
      createAgentsByScenarioResource: () => mockAgentsResource,
    };

    await TestBed.configureTestingModule({
      imports: [ScenarioOverview],
      providers: [
        provideRouter([]),
        { provide: ChatGraphService, useValue: chatGraphSpy },
        { provide: ScenarioService, useValue: scenarioStub },
      ],
    }).compileComponents();

    router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.resolveTo(true);
    fixture = TestBed.createComponent(ScenarioOverview);
    fixture.detectChanges();
  });

  it('starts an ADK classroom run and navigates to /app/classroom', () => {
    chatGraphSpy.startClassroomRun.and.returnValue(of('run-1'));

    fixture.componentInstance.onBeginSimulation();

    expect(chatGraphSpy.startClassroomRun).toHaveBeenCalledWith(4, 'How many fish?');
    expect(router.navigate).toHaveBeenCalledWith(['/app/classroom']);
  });

  it('displays error message when starting the run fails', () => {
    chatGraphSpy.startClassroomRun.and.returnValue(throwError(() => new Error('Backend down')));

    fixture.componentInstance.onBeginSimulation();
    fixture.detectChanges();

    expect((fixture.nativeElement as HTMLElement).textContent).toContain('Backend down');
    expect(router.navigate).not.toHaveBeenCalled();
  });
});
