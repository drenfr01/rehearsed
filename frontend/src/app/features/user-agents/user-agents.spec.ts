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

  it('should build scenarioNames and personalityNames lookups', async () => {
    fixture.detectChanges();
    httpTesting.expectOne(`${ucUrl}/agents`).flush([]);
    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/scenario/get-all`)
      .flush([{ id: 4, name: 'Linear Systems' }]);
    httpTesting.expectOne(`${ucUrl}/agent-personalities`).flush([{ id: 5, name: 'Playful' }]);
    httpTesting.expectOne(`${ucUrl}/agent-voices`).flush([]);
    await fixture.whenStable();
    fixture.detectChanges();

    expect(component.scenarioNames().get(4)).toBe('Linear Systems');
    expect(component.scenarioNames().get(999)).toBeUndefined();
    expect(component.personalityNames().get(5)).toBe('Playful');
    expect(component.personalityNames().get(999)).toBeUndefined();
  });
});
