import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { AGENT_DISPLAY_COLORS } from '@core/utils/agent-display-colors.util';
import { environment } from '../../../environments/environment';
import { UserAgents } from './user-agents';

describe('UserAgents', () => {
  let component: UserAgents;
  let fixture: ComponentFixture<UserAgents>;
  let httpTesting: HttpTestingController;
  const ucUrl = `${environment.baseUrl}/api/v1/user-content`;

  beforeEach(async () => {
    localStorage.clear();
    await TestBed.configureTestingModule({
      imports: [UserAgents],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(UserAgents);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  async function flushInit() {
    fixture.detectChanges();
    httpTesting.expectOne(`${ucUrl}/agents`).flush([]);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/get-all`).flush([]);
    httpTesting.expectOne(`${ucUrl}/agent-personalities`).flush([]);
    httpTesting.expectOne(`${ucUrl}/agent-voices`).flush([]);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load all data on init', async () => {
    await flushInit();
    expect(component.isLoading()).toBeFalse();
    expect(component.agents()).toEqual([]);
  });

  it('should export AGENT_DISPLAY_COLORS', () => {
    expect(AGENT_DISPLAY_COLORS.length).toBeGreaterThan(0);
    expect(AGENT_DISPLAY_COLORS[0]).toEqual(
      jasmine.objectContaining({ value: jasmine.any(String), label: jasmine.any(String) }),
    );
  });

  it('should toggle create form', async () => {
    await flushInit();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeTrue();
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

    it('should format valid date', async () => {
      await flushInit();
      expect(component.formatDate('2025-01-01')).not.toBe('N/A');
    });
  });
});
