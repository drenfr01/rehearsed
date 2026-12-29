import { ComponentFixture, TestBed } from '@angular/core/testing';
import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter, Router } from '@angular/router';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Subject, throwError } from 'rxjs';
import { ScenarioAdminResponse, ScenarioWithOwnerResponse } from '@core/api';
import { UserContentService } from '@core/services/user-content.service';
import { environment } from '../../../environments/environment';
import { ScenarioSelection } from './scenario-selection';

function makeScenario(
  overrides: Partial<ScenarioWithOwnerResponse> = {},
): ScenarioWithOwnerResponse {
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
  let fixture: ComponentFixture<ScenarioSelection>;
  let httpTesting: HttpTestingController;
  let userContentSpy: jasmine.SpyObj<UserContentService>;
  let router: Router;

  const scenariosUrl = `${environment.baseUrl}/api/v1/scenario/get-all`;
  const setCurrentUrl = `${environment.baseUrl}/api/v1/scenario/set-current-by-id`;

  beforeEach(async () => {
    localStorage.clear();
    userContentSpy = jasmine.createSpyObj<UserContentService>('UserContentService', [
      'copyGlobalScenario',
    ]);

    await TestBed.configureTestingModule({
      imports: [ScenarioSelection],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: UserContentService, useValue: userContentSpy },
      ],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.resolveTo(true);

    fixture = TestBed.createComponent(ScenarioSelection);
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  async function flushScenarios(
    scenarios: ScenarioWithOwnerResponse[] = [
      makeScenario({ id: 1, name: 'Global Task', owner_id: null, is_global: true }),
      makeScenario({ id: 2, name: 'My Task', owner_id: 5, is_global: false }),
    ],
  ) {
    fixture.detectChanges();
    const req = httpTesting.expectOne(scenariosUrl);
    expect(req.request.method).toBe('GET');
    req.flush(scenarios);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('loads scenarios and renders global and local badges', async () => {
    await flushScenarios();
    const cards = Array.from(
      fixture.nativeElement.querySelectorAll('.scenario-card'),
    ) as HTMLElement[];
    expect(cards.length).toBe(2);
    expect(cards[0].querySelector('.scenario-title')?.textContent?.trim()).toBe('Global Task');
    expect(cards[0].querySelector('.scenario-type-badge.global')).not.toBeNull();
    expect(cards[1].querySelector('.scenario-title')?.textContent?.trim()).toBe('My Task');
    expect(cards[1].querySelector('.scenario-type-badge.local')).not.toBeNull();
  });

  it('renders error message when loading scenarios fails', async () => {
    fixture.detectChanges();
    httpTesting
      .expectOne(scenariosUrl)
      .flush({ detail: 'Load failed' }, { status: 500, statusText: 'Server Error' });
    await fixture.whenStable();
    fixture.detectChanges();

    const errorEl = fixture.nativeElement.querySelector('.error-message') as HTMLElement;
    expect(errorEl?.textContent?.trim()).toBe('Load failed');
    expect(fixture.nativeElement.querySelector('.loading-container')).toBeNull();
  });

  it('selects a scenario via View Details button and navigates to overview', async () => {
    const scenarios = [
      makeScenario({ id: 1, name: 'Global Task', owner_id: null, is_global: true }),
      makeScenario({ id: 2, name: 'My Task', owner_id: 5, is_global: false }),
    ];
    await flushScenarios(scenarios);

    const buttons = Array.from(
      fixture.nativeElement.querySelectorAll('.view-details-button'),
    ) as HTMLButtonElement[];
    buttons[1].click();

    const req = httpTesting.expectOne(setCurrentUrl);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({ scenario_id: 2 });
    req.flush(scenarios[1]);

    expect(router.navigate).toHaveBeenCalledWith(['/app/scenario-overview'], { replaceUrl: true });
  });

  it('renders Copy to My Scenarios button only on global cards and reloads after copy', async () => {
    await flushScenarios();
    const copied = makeScenario({
      id: 3,
      name: 'Copied',
      owner_id: 5,
      is_global: false,
      created_at: new Date().toISOString(),
    }) as ScenarioAdminResponse;
    userContentSpy.copyGlobalScenario.and.returnValue(new Subject<ScenarioAdminResponse>());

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

    const pendingCopy = new Subject<ScenarioAdminResponse>();
    userContentSpy.copyGlobalScenario.and.returnValue(pendingCopy.asObservable());
    globalCopyBtn?.click();
    fixture.detectChanges();

    expect(userContentSpy.copyGlobalScenario).toHaveBeenCalledWith(1);
    pendingCopy.next(copied);
    pendingCopy.complete();
    fixture.detectChanges();

    const reloadReq = httpTesting.expectOne(scenariosUrl);
    expect(reloadReq.request.method).toBe('GET');
    reloadReq.flush([makeScenario({ id: 1, name: 'Global Task' }), copied]);
    await fixture.whenStable();
    fixture.detectChanges();
  });

  it('shows Copying... only on the clicked global card while copy is in flight and disables all copy buttons', async () => {
    const pendingCopy = new Subject<ScenarioAdminResponse>();
    await flushScenarios([
      makeScenario({ id: 1, name: 'Global One', owner_id: null, is_global: true }),
      makeScenario({ id: 2, name: 'Global Two', owner_id: null, is_global: true }),
    ]);
    userContentSpy.copyGlobalScenario.and.returnValue(pendingCopy.asObservable());

    const getButtons = () =>
      Array.from(
        fixture.nativeElement.querySelectorAll('.copy-scenario-button'),
      ) as HTMLButtonElement[];

    const [firstBtn] = getButtons();
    firstBtn.click();
    fixture.detectChanges();

    const [activeFirstBtn, secondBtn] = getButtons();
    expect(activeFirstBtn.textContent).toContain('Copying...');
    expect(secondBtn.textContent).toContain('Copy to My Scenarios');
    expect(activeFirstBtn.disabled).toBeTrue();
    expect(secondBtn.disabled).toBeTrue();

    const copied = makeScenario({
      id: 3,
      name: 'Copied',
      owner_id: 5,
      is_global: false,
      created_at: new Date().toISOString(),
    }) as ScenarioAdminResponse;
    pendingCopy.next(copied);
    pendingCopy.complete();
    fixture.detectChanges();

    httpTesting.expectOne(scenariosUrl).flush([copied]);
    await fixture.whenStable();
    fixture.detectChanges();
  });

  it('displays error toast and resets copy state when copying a global scenario fails', async () => {
    await flushScenarios();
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
