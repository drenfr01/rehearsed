import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { environment } from '../../../environments/environment';
import { AdminScenarios } from './admin-scenarios';

describe('AdminScenarios', () => {
  let component: AdminScenarios;
  let fixture: ComponentFixture<AdminScenarios>;
  let httpTesting: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AdminScenarios],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AdminScenarios);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
  });

  async function flushInit(mockScenarios: unknown[] = []) {
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/admin/scenarios`).flush(mockScenarios);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load scenarios on init', async () => {
    const mockScenarios = [
      {
        id: 1,
        name: 'S1',
        description: 'd',
        overview: 'o',
        system_instructions: 'si',
        initial_prompt: 'ip',
        teaching_objectives: 'to',
        created_at: '2026-01-01T00:00:00Z',
      },
    ];
    await flushInit(mockScenarios);
    expect(component.scenarios().length).toBe(1);
    expect(component.isLoading()).toBeFalse();
  });

  it('should toggle create form', async () => {
    await flushInit();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeTrue();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeFalse();
  });

  it('should have create form with required fields', async () => {
    await flushInit();
    const form = component.createScenarioForm;
    expect(form.controls['name']).toBeTruthy();
    expect(form.controls['description']).toBeTruthy();
    expect(form.controls['overview']).toBeTruthy();
    expect(form.controls['system_instructions']).toBeTruthy();
    expect(form.controls['initial_prompt']).toBeTruthy();
    expect(form.controls['teaching_objectives']).toBeTruthy();
  });

  describe('formatDate', () => {
    it('should return N/A for null/undefined', async () => {
      await flushInit();
      expect(component.formatDate(null)).toBe('N/A');
      expect(component.formatDate(undefined)).toBe('N/A');
    });

    it('should format valid date', async () => {
      await flushInit();
      expect(component.formatDate('2025-06-01T00:00:00Z')).not.toBe('N/A');
    });
  });
});
