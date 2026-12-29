import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { environment } from '../../../environments/environment';
import { AdminFeedback } from './admin-feedback';

describe('AdminFeedback', () => {
  let component: AdminFeedback;
  let fixture: ComponentFixture<AdminFeedback>;
  let httpTesting: HttpTestingController;

  beforeEach(async () => {
    localStorage.clear();
    await TestBed.configureTestingModule({
      imports: [AdminFeedback],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(AdminFeedback);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  async function flushInit() {
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/admin/feedback`).flush([]);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/get-all`).flush([]);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load data on init via httpResource', async () => {
    await flushInit();
    expect(component.feedbacks()).toEqual([]);
    expect(component.scenarios()).toEqual([]);
    expect(component.isLoading()).toBeFalse();
  });

  it('should have feedback types', async () => {
    await flushInit();
    expect(component.feedbackTypes).toEqual(['inline', 'summary']);
  });

  it('should toggle create form', async () => {
    await flushInit();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeTrue();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeFalse();
  });

  it('should map feedback types and scenario names', async () => {
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/admin/feedback`).flush([]);
    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/scenario/get-all`)
      .flush([{ id: 7, name: 'Fish Tank' }]);
    await fixture.whenStable();
    fixture.detectChanges();

    expect(component.feedbackTypeLabels.inline).toBe('Inline');
    expect(component.feedbackTypeLabels.summary).toBe('Summary');
    expect(component.scenarioNames().get(7)).toBe('Fish Tank');
    expect(component.scenarioNames().get(999)).toBeUndefined();
  });
});
