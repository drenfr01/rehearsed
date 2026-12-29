import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of, Subject, throwError } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { RegistrationResponse } from '../../core/models/login-session.model';
import { Register } from './register.component';

const MOCK_REGISTRATION_RESPONSE: RegistrationResponse = {
  message: 'Account created',
  email: 'teacher@example.com',
};

describe('Register', () => {
  let component: Register;
  let fixture: ComponentFixture<Register>;
  let authServiceSpy: jasmine.SpyObj<AuthService>;

  const getInputs = (): HTMLInputElement[] =>
    Array.from(fixture.nativeElement.querySelectorAll('input') as NodeListOf<HTMLInputElement>);

  const getEmailInput = (): HTMLInputElement => getInputs()[0];
  const getPasswordInput = (): HTMLInputElement => getInputs()[1];
  const getConfirmInput = (): HTMLInputElement => getInputs()[2];

  const getSubmitButton = (): HTMLButtonElement =>
    fixture.nativeElement.querySelector('button[type="submit"]') as HTMLButtonElement;

  const getErrors = (): string[] =>
    Array.from(fixture.nativeElement.querySelectorAll('mat-error') as NodeListOf<HTMLElement>).map(
      (el) => el.textContent?.trim() ?? '',
    );

  const getChecklistMetStates = (): boolean[] =>
    Array.from(
      fixture.nativeElement.querySelectorAll(
        '.password-requirements li',
      ) as NodeListOf<HTMLElement>,
    ).map((el) => el.classList.contains('met'));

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
    authServiceSpy = jasmine.createSpyObj('AuthService', ['register']);

    await TestBed.configureTestingModule({
      imports: [Register],
      providers: [{ provide: AuthService, useValue: authServiceSpy }, provideRouter([])],
    }).compileComponents();

    fixture = TestBed.createComponent(Register);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => localStorage.clear());

  it('should create with disabled submit button by default', () => {
    expect(component).toBeTruthy();
    expect(getSubmitButton().disabled).toBeTrue();
    expect(getErrors()).toEqual([]);
  });

  describe('password validation and checklist DOM', () => {
    it('updates checklist classes for length, uppercase, lowercase, number, and special char', () => {
      setInputValue(getPasswordInput(), 'Ab1!');
      expect(getChecklistMetStates()).toEqual([false, true, true, true, true]);

      setInputValue(getPasswordInput(), 'abcdefg1');
      expect(getChecklistMetStates()).toEqual([true, false, true, true, false]);

      setInputValue(getPasswordInput(), 'ABCDEFG!');
      expect(getChecklistMetStates()).toEqual([true, true, false, false, true]);

      setInputValue(getPasswordInput(), 'Abcdefg1!');
      expect(getChecklistMetStates()).toEqual([true, true, true, true, true]);
    });

    it('renders only the minLength error for short weak passwords', () => {
      setInputValue(getPasswordInput(), 'abc', true);
      expect(getErrors()).toEqual(['Password must be at least 8 characters']);
    });

    it('renders the strength error for 8+ char weak passwords', () => {
      setInputValue(getPasswordInput(), 'abcdefgh', true);
      expect(getErrors()).toEqual([
        'Password must include uppercase, lowercase, number, and special character',
      ]);
    });
  });

  describe('password matching and submission', () => {
    it('shows mismatch indicator and error when passwords differ', () => {
      setInputValue(getPasswordInput(), 'Password1!');
      setInputValue(getConfirmInput(), 'Different1!', true);

      const indicator = fixture.nativeElement.querySelector(
        '.password-match-indicator',
      ) as HTMLElement;
      expect(indicator.classList.contains('no-match')).toBeTrue();
      expect(indicator.textContent).toContain('Passwords do not match');
      expect(getErrors()).toEqual(['Passwords do not match']);
      expect(getSubmitButton().disabled).toBeTrue();
    });

    it('does not show mismatch banner when submitting with empty confirmPassword', () => {
      setInputValue(getEmailInput(), 'teacher@example.com');
      setInputValue(getPasswordInput(), 'Password1!');

      const formEl = fixture.nativeElement.querySelector('form') as HTMLFormElement;
      formEl.dispatchEvent(new Event('submit'));
      fixture.detectChanges();

      expect(fixture.nativeElement.querySelector('.error-message')).toBeNull();
      expect(authServiceSpy.register).not.toHaveBeenCalled();
    });

    it('submits valid registration and renders success message', () => {
      authServiceSpy.register.and.returnValue(of(MOCK_REGISTRATION_RESPONSE));

      setInputValue(getEmailInput(), 'teacher@example.com', true);
      setInputValue(getPasswordInput(), 'Password1!', true);
      setInputValue(getConfirmInput(), 'Password1!', true);

      const indicator = fixture.nativeElement.querySelector(
        '.password-match-indicator',
      ) as HTMLElement;
      expect(indicator.classList.contains('match')).toBeTrue();
      expect(getSubmitButton().disabled).toBeFalse();

      getSubmitButton().click();
      fixture.detectChanges();

      expect(authServiceSpy.register).toHaveBeenCalledWith('teacher@example.com', 'Password1!');
      expect(fixture.nativeElement.textContent).toContain('Registration Successful!');
    });

    it('shows error message on failure, clears on retry, and ignores duplicate submits', () => {
      const pendingRegister = new Subject<RegistrationResponse>();
      authServiceSpy.register.and.returnValues(
        throwError(() => new Error('Email already registered')),
        pendingRegister.asObservable(),
      );

      setInputValue(getEmailInput(), 'teacher@example.com');
      setInputValue(getPasswordInput(), 'Password1!');
      setInputValue(getConfirmInput(), 'Password1!');

      getSubmitButton().click();
      fixture.detectChanges();
      expect(fixture.nativeElement.querySelector('.error-message')?.textContent?.trim()).toBe(
        'Email already registered',
      );

      const formEl = fixture.nativeElement.querySelector('form') as HTMLFormElement;
      formEl.dispatchEvent(new Event('submit'));
      fixture.detectChanges();
      formEl.dispatchEvent(new Event('submit'));
      fixture.detectChanges();

      expect(fixture.nativeElement.querySelector('.error-message')).toBeNull();
      expect(authServiceSpy.register).toHaveBeenCalledTimes(2);
      pendingRegister.complete();
    });

    it('surfaces backend detail message from HttpErrorResponse', () => {
      authServiceSpy.register.and.returnValue(
        throwError(
          () =>
            new HttpErrorResponse({
              status: 400,
              error: { detail: 'Email already registered' },
            }),
        ),
      );

      setInputValue(getEmailInput(), 'teacher@example.com');
      setInputValue(getPasswordInput(), 'Password1!');
      setInputValue(getConfirmInput(), 'Password1!');
      getSubmitButton().click();
      fixture.detectChanges();

      expect(fixture.nativeElement.querySelector('.error-message')?.textContent?.trim()).toBe(
        'Email already registered',
      );
    });
  });
});
