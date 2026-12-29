import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { environment } from '../../../environments/environment';
import { UserPersonalities } from './user-personalities';

describe('UserPersonalities', () => {
  let component: UserPersonalities;
  let fixture: ComponentFixture<UserPersonalities>;
  let httpTesting: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [UserPersonalities],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(UserPersonalities);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
  });

  async function flushInit(mockData: unknown[] = []) {
    fixture.detectChanges();
    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/user-content/agent-personalities`)
      .flush(mockData);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load personalities on init', async () => {
    const mockData = [{ id: 1, name: 'Curious', personality_description: 'desc', created_at: '' }];
    await flushInit(mockData);
    expect(component.personalities().length).toBe(1);
    expect(component.isLoading()).toBeFalse();
  });

  it('should toggle create form', async () => {
    await flushInit();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeTrue();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeFalse();
  });

  it('should have form with name and personality_description', async () => {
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

    it('should format valid date', async () => {
      await flushInit();
      expect(component.formatDate('2025-01-01')).not.toBe('N/A');
    });
  });
});
