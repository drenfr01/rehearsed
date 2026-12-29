import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { environment } from '../../../environments/environment';
import { UserFeedback } from './user-feedback';

describe('UserFeedback', () => {
  let component: UserFeedback;
  let fixture: ComponentFixture<UserFeedback>;
  let httpTesting: HttpTestingController;

  beforeEach(async () => {
    localStorage.clear();
    await TestBed.configureTestingModule({
      imports: [UserFeedback],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    httpTesting = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(UserFeedback);
    component = fixture.componentInstance;
  });

  afterEach(() => {
    httpTesting.verify();
    localStorage.clear();
  });

  async function flushInit() {
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/user-content/feedback`).flush([]);
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/scenario/get-all`).flush([]);
    await fixture.whenStable();
    fixture.detectChanges();
  }

  it('should create', async () => {
    await flushInit();
    expect(component).toBeTruthy();
  });

  it('should load data on init', async () => {
    await flushInit();
    expect(component.feedbacks()).toEqual([]);
    expect(component.scenarios()).toEqual([]);
    expect(component.isLoading()).toBeFalse();
  });

  it('should toggle create form', async () => {
    await flushInit();
    component.toggleCreateForm();
    expect(component.showCreateForm()).toBeTrue();
  });

  it('should map feedback types and scenario names', async () => {
    fixture.detectChanges();
    httpTesting.expectOne(`${environment.baseUrl}/api/v1/user-content/feedback`).flush([]);
    httpTesting
      .expectOne(`${environment.baseUrl}/api/v1/scenario/get-all`)
      .flush([{ id: 3, name: 'Ratio Tables' }]);
    await fixture.whenStable();
    fixture.detectChanges();

    expect(component.feedbackTypeLabels.inline).toBe('Inline');
    expect(component.feedbackTypeLabels.summary).toBe('Summary');
    expect(component.scenarioNames().get(3)).toBe('Ratio Tables');
    expect(component.scenarioNames().get(1)).toBeUndefined();
  });
});
