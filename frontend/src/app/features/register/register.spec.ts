import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { Register } from './register.component';

describe('Register', () => {
  let component: Register;
  let fixture: ComponentFixture<Register>;

  beforeEach(async () => {
    localStorage.clear();
    await TestBed.configureTestingModule({
      imports: [Register],
      providers: [provideHttpClient(withXhr()), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    fixture = TestBed.createComponent(Register);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => localStorage.clear());

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('should have email, password, and confirmPassword fields', () => {
    expect(component.form.email).toBeTruthy();
    expect(component.form.password).toBeTruthy();
    expect(component.form.confirmPassword).toBeTruthy();
  });

  it('should be invalid by default', () => {
    expect(component.form().valid()).toBeFalse();
  });

  describe('password validation', () => {
    it('hasMinLength should return false for short passwords', () => {
      component.form.password().value.set('Ab1!');
      expect(component['hasMinLength']()).toBeFalse();
    });

    it('hasMinLength should return true for 8+ char passwords', () => {
      component.form.password().value.set('Abcdefg1!');
      expect(component['hasMinLength']()).toBeTrue();
    });

    it('hasUppercase should detect uppercase letters', () => {
      component.form.password().value.set('abcdefg');
      expect(component['hasUppercase']()).toBeFalse();
      component.form.password().value.set('Abcdefg');
      expect(component['hasUppercase']()).toBeTrue();
    });

    it('hasLowercase should detect lowercase letters', () => {
      component.form.password().value.set('ABCDEFG');
      expect(component['hasLowercase']()).toBeFalse();
      component.form.password().value.set('ABCDEFg');
      expect(component['hasLowercase']()).toBeTrue();
    });

    it('hasNumber should detect numbers', () => {
      component.form.password().value.set('Abcdefg!');
      expect(component['hasNumber']()).toBeFalse();
      component.form.password().value.set('Abcdefg1!');
      expect(component['hasNumber']()).toBeTrue();
    });

    it('hasSpecialChar should detect special characters', () => {
      component.form.password().value.set('Abcdefg1');
      expect(component['hasSpecialChar']()).toBeFalse();
      component.form.password().value.set('Abcdefg1!');
      expect(component['hasSpecialChar']()).toBeTrue();
    });
  });

  describe('passwordsMatch', () => {
    it('should return false when passwords differ', () => {
      component.form.password().value.set('Password1!');
      component.form.confirmPassword().value.set('Different1!');
      expect(component['passwordsMatch']()).toBeFalse();
      expect(
        component.form
          .confirmPassword()
          .errors()
          .map((e) => e.kind),
      ).toContain('mismatch');
    });

    it('should return true when passwords match and form is valid', () => {
      component.form.email().value.set('teacher@example.com');
      component.form.password().value.set('Password1!');
      component.form.confirmPassword().value.set('Password1!');
      expect(component['passwordsMatch']()).toBeTrue();
      expect(component.form().valid()).toBeTrue();
    });
  });
});
