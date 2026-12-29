import { ComponentFixture, TestBed } from '@angular/core/testing';
import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter, Router } from '@angular/router';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of, Subject, throwError } from 'rxjs';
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
        provideHttpClient(),
        provideHttpClientTesting(),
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

  it('loads scenarios and renders global and local badges', () => {
    expect(scenarioSpy.getScenarios).toHaveBeenCalledTimes(1);
    const cards = Array.from(
      fixture.nativeElement.querySelectorAll('.scenario-card'),
    ) as HTMLElement[];
    expect(cards.length).toBe(2);
    expect(cards[0].querySelector('.scenario-title')?.textContent?.trim()).toBe('Global Task');
    expect(cards[0].querySelector('.scenario-type-badge.global')).not.toBeNull();
    expect(cards[1].querySelector('.scenario-title')?.textContent?.trim()).toBe('My Task');
    expect(cards[1].querySelector('.scenario-type-badge.local')).not.toBeNull();
  });

  it('renders error message when loading scenarios fails', () => {
    scenarioSpy.getScenarios.and.returnValue(throwError(() => new Error('Load failed')));
    component.loadScenarios();
    fixture.detectChanges();

    const errorEl = fixture.nativeElement.querySelector('.error-message') as HTMLElement;
    expect(errorEl?.textContent?.trim()).toBe('Load failed');
    expect(fixture.nativeElement.querySelector('.loading-container')).toBeNull();
  });

  it('selects a scenario via View Details button and navigates to overview', () => {
    const buttons = Array.from(
      fixture.nativeElement.querySelectorAll('.view-details-button'),
    ) as HTMLButtonElement[];
    buttons[1].click();

    expect(scenarioSpy.setCurrentScenario).toHaveBeenCalledWith(2);
    expect(router.navigate).toHaveBeenCalledWith(['/app/scenario-overview'], { replaceUrl: true });
  });

  it('copies a global scenario and reloads scenarios list', () => {
    const globalScenario = makeScenario({ id: 1, name: 'Global Task' });
    component.copyToMyScenarios(globalScenario);
    fixture.detectChanges();

    expect(userContentSpy.copyGlobalScenario).toHaveBeenCalledWith(1);
    expect(scenarioSpy.getScenarios).toHaveBeenCalledTimes(2);
  });

  it('renders Copy to My Scenarios button only on global cards and triggers copy on click', () => {
    const cards = Array.from(
      fixture.nativeElement.querySelectorAll('.scenario-card'),
    ) as HTMLElement[];
    const globalCopyBtn = cards[0].querySelector(
      '.copy-scenario-button',
    ) as HTMLButtonElement | null;
    const localCopyBtn = cards[1].querySelector(
      '.copy-scenario-button',
    ) as HTMLButtonElement | null;

    expect(globalCopyBtn).not.toBeNull();
    expect(globalCopyBtn?.textContent).toContain('Copy to My Scenarios');
    expect(localCopyBtn).toBeNull();

    globalCopyBtn?.click();
    fixture.detectChanges();

    expect(userContentSpy.copyGlobalScenario).toHaveBeenCalledWith(1);
    expect(scenarioSpy.getScenarios).toHaveBeenCalledTimes(2);
  });

  it('shows Copying... only on the clicked global card while copy is in flight and disables all copy buttons', () => {
    const pendingCopy = new Subject<Scenario>();
    scenarioSpy.getScenarios.and.returnValue(
      of([
        makeScenario({ id: 1, name: 'Global One', owner_id: null, is_global: true }),
        makeScenario({ id: 2, name: 'Global Two', owner_id: null, is_global: true }),
      ]),
    );
    userContentSpy.copyGlobalScenario.and.returnValue(pendingCopy.asObservable());

    component.loadScenarios();
    fixture.detectChanges();

    const getButtons = () =>
      Array.from(
        fixture.nativeElement.querySelectorAll('.copy-scenario-button'),
      ) as HTMLButtonElement[];

    let [firstBtn] = getButtons();
    firstBtn.click();
    fixture.detectChanges();

    let secondBtn: HTMLButtonElement;
    [firstBtn, secondBtn] = getButtons();
    expect(firstBtn.textContent).toContain('Copying...');
    expect(secondBtn.textContent).toContain('Copy to My Scenarios');
    expect(firstBtn.disabled).toBeTrue();
    expect(secondBtn.disabled).toBeTrue();

    pendingCopy.next(makeScenario({ id: 3, name: 'Copied', owner_id: 5, is_global: false }));
    pendingCopy.complete();
    fixture.detectChanges();

    [firstBtn, secondBtn] = getButtons();
    expect(firstBtn.textContent).toContain('Copy to My Scenarios');
    expect(secondBtn.textContent).toContain('Copy to My Scenarios');
    expect(firstBtn.disabled).toBeFalse();
    expect(secondBtn.disabled).toBeFalse();
  });

  it('displays error toast and resets copy state when copying a global scenario fails', () => {
    const snackBar = fixture.debugElement.injector.get(MatSnackBar);
    const snackBarSpy = spyOn(snackBar, 'open');
    userContentSpy.copyGlobalScenario.and.returnValue(
      throwError(
        () => new HttpErrorResponse({ status: 400, error: { detail: 'Copy limit reached' } }),
      ),
    );

    const copyBtn = fixture.nativeElement.querySelector(
      '.copy-scenario-button',
    ) as HTMLButtonElement;
    copyBtn.click();
    fixture.detectChanges();

    expect(snackBarSpy).toHaveBeenCalledWith('Copy limit reached', 'Close', { duration: 5000 });
    expect(copyBtn.textContent).toContain('Copy to My Scenarios');
    expect(copyBtn.disabled).toBeFalse();
  });
});
