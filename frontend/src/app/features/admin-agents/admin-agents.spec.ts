import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { MatSnackBar } from '@angular/material/snack-bar';
import { environment } from '../../../environments/environment';
import { AdminAgents } from './admin-agents';

describe('AdminAgents', () => {
  let component: AdminAgents;
  let fixture: ComponentFixture<AdminAgents>;
  let httpTesting: HttpTestingController;
  const adminUrl = `${environment.baseUrl}/api/v1/admin`;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AdminAgents],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AdminAgents);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
  });

  async function flushInit() {
    fixture.detectChanges();
    httpTesting.expectOne(`${adminUrl}/agents`).flush([]);
    httpTesting.expectOne(`${adminUrl}/scenarios`).flush([]);
    httpTesting.expectOne(`${adminUrl}/agent-personalities`).flush([]);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/user-content/agent-voices`).flush([]);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/avatars`).flush([]);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load all data on init', async () => {
    await flushInit();
    expect(component.agents()).toEqual([]);
    expect(component.scenarios()).toEqual([]);
    expect(component.personalities()).toEqual([]);
    expect(component.voices()).toEqual([]);
    expect(component.avatars()).toEqual([]);
    expect(component.isLoading()).toBeFalse();
  });

  it('should toggle create form', async () => {
    await flushInit();
    expect(component.showCreateForm()).toBeFalse();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeTrue();
  });

  it('should have create form with required fields', async () => {
    await flushInit();
    expect(component.createAgentForm.controls['id']).toBeTruthy();
    expect(component.createAgentForm.controls['name']).toBeTruthy();
    expect(component.createAgentForm.controls['scenario_id']).toBeTruthy();
    expect(component.createAgentForm.controls['agent_personality_id']).toBeTruthy();
    expect(component.createAgentForm.controls['avatar_gcs_uri']).toBeTruthy();
  });

  it('should build scenarioNames and personalityNames lookups', async () => {
    fixture.detectChanges();
    httpTesting.expectOne(`${adminUrl}/agents`).flush([]);
    httpTesting.expectOne(`${adminUrl}/scenarios`).flush([{ id: 1, name: 'Fish Tank' }]);
    httpTesting.expectOne(`${adminUrl}/agent-personalities`).flush([{ id: 2, name: 'Curious' }]);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/user-content/agent-voices`).flush([]);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/avatars`).flush([]);
    await fixture.whenStable();
    fixture.detectChanges();

    expect(component.scenarioNames().get(1)).toBe('Fish Tank');
    expect(component.scenarioNames().get(999)).toBeUndefined();
    expect(component.personalityNames().get(2)).toBe('Curious');
    expect(component.personalityNames().get(999)).toBeUndefined();
  });

  it('should surface errors when lookup resources fail to load', async () => {
    const snackBar = fixture.debugElement.injector.get(MatSnackBar);
    const openSpy = spyOn(snackBar, 'open');
    spyOn(console, 'error');

    fixture.detectChanges();
    httpTesting.expectOne(`${adminUrl}/agents`).flush([]);
    httpTesting
      .expectOne(`${adminUrl}/scenarios`)
      .flush({ detail: 'boom' }, { status: 500, statusText: 'Server Error' });
    httpTesting.expectOne(`${adminUrl}/agent-personalities`).flush([]);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/user-content/agent-voices`).flush([]);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/avatars`).flush([]);
    await fixture.whenStable();
    fixture.detectChanges();

    expect(openSpy).toHaveBeenCalledWith('Failed to load scenarios', 'Close', { duration: 3000 });
  });
});
