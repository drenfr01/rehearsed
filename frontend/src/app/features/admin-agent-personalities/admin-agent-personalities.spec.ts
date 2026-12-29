import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { environment } from '../../../environments/environment';
import { AdminAgentPersonalities } from './admin-agent-personalities';

describe('AdminAgentPersonalities', () => {
  let component: AdminAgentPersonalities;
  let fixture: ComponentFixture<AdminAgentPersonalities>;
  let httpTesting: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AdminAgentPersonalities],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AdminAgentPersonalities);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
  });

  async function flushInit(mockPersonalities: unknown[] = []) {
    fixture.detectChanges();
    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/admin/agent-personalities`)
      .flush(mockPersonalities);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load personalities on init', async () => {
    const mockPersonalities = [
      {
        id: 1,
        name: 'Curious',
        personality_description: 'desc',
        created_at: '2026-01-01T00:00:00Z',
      },
    ];
    await flushInit(mockPersonalities);
    expect(component.personalities()).toEqual(mockPersonalities);
    expect(component.isLoading()).toBeFalse();
  });

  it('should handle load error', async () => {
    fixture.detectChanges();
    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/admin/agent-personalities`)
      .flush('error', { status: 500, statusText: 'Server Error' });
    await fixture.whenStable();
    fixture.detectChanges();
    expect(component.isLoading()).toBeFalse();
    expect(component.personalities()).toEqual([]);
  });

  it('should toggle create form', async () => {
    await flushInit();
    expect(component.showCreateForm()).toBeFalse();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeTrue();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeFalse();
  });

  it('should have displayed columns', async () => {
    await flushInit();
    expect(component.displayedColumns).toContain('name');
    expect(component.displayedColumns).toContain('actions');
  });

  it('should have a create form with name and personality_description', async () => {
    await flushInit();
    expect(component.createPersonalityForm.controls['name']).toBeTruthy();
    expect(component.createPersonalityForm.controls['personality_description']).toBeTruthy();
  });

  describe('formatDate', () => {
    it('should return N/A for null/undefined', async () => {
      await flushInit();
      expect(component.formatDate(null)).toBe('N/A');
      expect(component.formatDate(undefined)).toBe('N/A');
    });

    it('should format valid date string', async () => {
      await flushInit();
      const result = component.formatDate('2025-01-15T10:30:00Z');
      expect(result).toBeTruthy();
      expect(result).not.toBe('N/A');
    });
  });
});
