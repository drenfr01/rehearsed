import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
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

  describe('getScenarioName', () => {
    it('should return Unknown for missing scenario', async () => {
      await flushInit();
      expect(component.getScenarioName(999)).toBe('Unknown');
    });
  });

  describe('getPersonalityName', () => {
    it('should return Unknown for missing personality', async () => {
      await flushInit();
      expect(component.getPersonalityName(999)).toBe('Unknown');
    });
  });

  describe('formatDate', () => {
    it('should return N/A for null', async () => {
      await flushInit();
      expect(component.formatDate(null)).toBe('N/A');
    });
  });
});
