import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { of, Subject, throwError } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { LoginResponse } from '../../core/models/login-session.model';
import { Login } from './login.component';

const MOCK_LOGIN_RESPONSE: LoginResponse = {
  access_token: 'mock-token',
  token_type: 'bearer',
  expires_at: '2027-01-01T00:00:00Z',
  is_admin: false,
};

describe('Login', () => {
  let component: Login;
  let fixture: ComponentFixture<Login>;
  let authServiceSpy: jasmine.SpyObj<AuthService>;
  let router: Router;

  const getInput = (type: 'email' | 'password'): HTMLInputElement =>
    fixture.nativeElement.querySelector(`input[type="${type}"]`) as HTMLInputElement;

  const getSubmitButton = (): HTMLButtonElement =>
    fixture.nativeElement.querySelector('button[type="submit"]') as HTMLButtonElement;

  const getErrors = (): string[] =>
    Array.from(fixture.nativeElement.querySelectorAll('mat-error') as NodeListOf<HTMLElement>).map(
      (el) => el.textContent?.trim() ?? '',
    );

  const setInputValue = (input: HTMLInputElement, value: string, blur = false): void => {
    input.value = value;
    input.dispatchEvent(new Event('input'));
    if (blur) {
      input.dispatchEvent(new Event('blur'));
    }
    fixture.detectChanges();
  };

  beforeEach(async () => {
    localStorage.clear();
    authServiceSpy = jasmine.createSpyObj('AuthService', ['login']);

    await TestBed.configureTestingModule({
      imports: [Login],
      providers: [{ provide: AuthService, useValue: authServiceSpy }, provideRouter([])],
    }).compileComponents();

    router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.resolveTo(true);

    fixture = TestBed.createComponent(Login);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => localStorage.clear());

  it('should create with disabled submit button by default', () => {
    expect(component).toBeTruthy();
    expect(getSubmitButton().disabled).toBeTrue();
    expect(getErrors()).toEqual([]);
  });

  it('should show required error on email blur when empty', () => {
    setInputValue(getInput('email'), '', true);
    expect(getErrors()).toContain('Email is required');
  });

  it('should show email format error on invalid email blur', () => {
    setInputValue(getInput('email'), 'not-an-email', true);
    expect(getErrors()).toContain('Please enter a valid email');
  });

  it('should show password minLength error on short password blur', () => {
    setInputValue(getInput('password'), 'short', true);
    expect(getErrors()).toContain('Password must be at least 6 characters');
  });

  it('should enable submit button with valid inputs and navigate on success', () => {
    authServiceSpy.login.and.returnValue(of(MOCK_LOGIN_RESPONSE));

    setInputValue(getInput('email'), 'user@test.com', true);
    setInputValue(getInput('password'), 'password123', true);
    expect(getSubmitButton().disabled).toBeFalse();
    expect(getErrors()).toEqual([]);

    getSubmitButton().click();
    fixture.detectChanges();

    expect(authServiceSpy.login).toHaveBeenCalledWith('user@test.com', 'password123');
    expect(router.navigate).toHaveBeenCalledWith(['/app/scenario-selection'], {
      replaceUrl: true,
    });
  });

  it('should display error on failed login and clear it on retry', () => {
    const retrySubject = new Subject<LoginResponse>();
    authServiceSpy.login.and.returnValues(
      throwError(() => new Error('Invalid credentials')),
      retrySubject.asObservable(),
    );

    setInputValue(getInput('email'), 'user@test.com');
    setInputValue(getInput('password'), 'password123');

    getSubmitButton().click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.error-message')?.textContent?.trim()).toBe(
      'Invalid credentials',
    );

    getSubmitButton().click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.error-message')).toBeNull();
    expect(getSubmitButton().disabled).toBeTrue();

    retrySubject.next(MOCK_LOGIN_RESPONSE);
    retrySubject.complete();
  });

  it('should ignore duplicate submits while loading', () => {
    const pendingLogin = new Subject<LoginResponse>();
    authServiceSpy.login.and.returnValue(pendingLogin.asObservable());

    setInputValue(getInput('email'), 'user@test.com');
    setInputValue(getInput('password'), 'password123');

    const formEl = fixture.nativeElement.querySelector('form') as HTMLFormElement;
    formEl.dispatchEvent(new Event('submit'));
    fixture.detectChanges();
    formEl.dispatchEvent(new Event('submit'));
    fixture.detectChanges();

    expect(authServiceSpy.login).toHaveBeenCalledTimes(1);
    pendingLogin.complete();
  });

  it('should surface backend detail message from HttpErrorResponse', () => {
    authServiceSpy.login.and.returnValue(
      throwError(
        () =>
          new HttpErrorResponse({
            status: 401,
            error: { detail: 'Incorrect email or password' },
          }),
      ),
    );

    setInputValue(getInput('email'), 'user@test.com');
    setInputValue(getInput('password'), 'password123');
    getSubmitButton().click();
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('.error-message')?.textContent?.trim()).toBe(
      'Incorrect email or password',
    );
  });
});
