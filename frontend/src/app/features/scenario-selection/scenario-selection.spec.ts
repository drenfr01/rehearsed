import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideAnimations } from '@angular/platform-browser/animations';
import { provideRouter, Router } from '@angular/router';
import { of, throwError } from 'rxjs';
import { ScenarioSelection } from './scenario-selection';
import { ScenarioService } from '../../core/services/scenario.service';
import { UserContentService } from '../../core/services/user-content.service';
import { Scenario } from '../../core/models/scenario.model';

function makeScenario(overrides: Partial<Scenario> = {}): Scenario {
  return {
    id: 1,
    name: 'Fish Tank',
    description: 'Equal groups task',
    overview: 'Elementary math overview',
    system_instructions: 'inst',
    initial_prompt: 'prompt',
    teaching_objectives: 'obj',
    created_at: new Date().toISOString(),
    owner_id: null,
    is_global: true,
    ...overrides,
  };
}

describe('ScenarioSelection', () => {
  let component: ScenarioSelection;
  let fixture: ComponentFixture<ScenarioSelection>;
  let scenarioSpy: jasmine.SpyObj<ScenarioService>;
  let userContentSpy: jasmine.SpyObj<UserContentService>;
  let router: Router;

  beforeEach(async () => {
    localStorage.clear();
    scenarioSpy = jasmine.createSpyObj<ScenarioService>('ScenarioService', [
      'getScenarios',
      'setCurrentScenario',
    ]);
    scenarioSpy.getScenarios.and.returnValue(
      of([
        makeScenario({ id: 1, name: 'Global Task', owner_id: null, is_global: true }),
        makeScenario({ id: 2, name: 'My Task', owner_id: 5, is_global: false }),
      ]),
    );
    scenarioSpy.setCurrentScenario.and.returnValue(of(makeScenario()));

    userContentSpy = jasmine.createSpyObj<UserContentService>('UserContentService', [
      'copyGlobalScenario',
    ]);
    userContentSpy.copyGlobalScenario.and.returnValue(
      of(makeScenario({ id: 3, name: 'Copied', owner_id: 5, is_global: false })),
    );

    await TestBed.configureTestingModule({
      imports: [ScenarioSelection],
      providers: [
        provideHttpClient(withXhr()),
        provideHttpClientTesting(),
        provideAnimations(),
        provideRouter([]),
        { provide: ScenarioService, useValue: scenarioSpy },
        { provide: UserContentService, useValue: userContentSpy },
      ],
    }).compileComponents();

    router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.resolveTo(true);

    fixture = TestBed.createComponent(ScenarioSelection);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => localStorage.clear());

  it('loads scenarios and splits global vs personal computed lists', () => {
    expect(scenarioSpy.getScenarios).toHaveBeenCalledTimes(1);
    expect(component['globalScenarios']().map((s) => s.name)).toEqual(['Global Task']);
    expect(component['myScenarios']().map((s) => s.name)).toEqual(['My Task']);
    expect(component['isLoading']()).toBeFalse();
  });

  it('surfaces error message when loading scenarios fails', () => {
    scenarioSpy.getScenarios.and.returnValue(throwError(() => new Error('Load failed')));
    component.loadScenarios();
    expect(component['error']()).toBe('Load failed');
    expect(component['isLoading']()).toBeFalse();
  });

  it('selects a scenario, sets current scenario, and navigates to overview', () => {
    const scenario = makeScenario({ id: 2, name: 'My Task', owner_id: 5, is_global: false });
    component.selectScenario(scenario);

    expect(scenarioSpy.setCurrentScenario).toHaveBeenCalledWith(2);
    expect(router.navigate).toHaveBeenCalledWith(['/app/scenario-overview'], { replaceUrl: true });
  });

  it('copies a global scenario and reloads scenarios list', () => {
    const globalScenario = makeScenario({ id: 1, name: 'Global Task' });
    component.copyToMyScenarios(globalScenario);

    expect(userContentSpy.copyGlobalScenario).toHaveBeenCalledWith(1);
    expect(scenarioSpy.getScenarios).toHaveBeenCalledTimes(2);
    expect(component['isCopying']()).toBeFalse();
  });
});
