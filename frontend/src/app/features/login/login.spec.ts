import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient, withXhr } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { Login } from './login.component';

describe('Login', () => {
  let component: Login;
  let fixture: ComponentFixture<Login>;

  beforeEach(async () => {
    localStorage.clear();
    await TestBed.configureTestingModule({
      imports: [Login],
      providers: [provideHttpClient(withXhr()), provideHttpClientTesting(), provideRouter([])],
    }).compileComponents();

    fixture = TestBed.createComponent(Login);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => localStorage.clear());

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('should have a form with email and password fields', () => {
    expect(component.form.email).toBeTruthy();
    expect(component.form.password).toBeTruthy();
  });

  it('should have an invalid form by default', () => {
    expect(component.form().valid()).toBeFalse();
  });

  it('should validate email is required', () => {
    const kinds = component.form
      .email()
      .errors()
      .map((e) => e.kind);
    expect(kinds).toContain('required');
  });

  it('should validate email format', () => {
    component.form.email().value.set('not-an-email');
    const kinds = component.form
      .email()
      .errors()
      .map((e) => e.kind);
    expect(kinds).toContain('email');
  });

  it('should validate password minimum length', () => {
    component.form.password().value.set('short');
    const kinds = component.form
      .password()
      .errors()
      .map((e) => e.kind);
    expect(kinds).toContain('minLength');
  });

  it('should be valid with correct inputs', () => {
    component.form.email().value.set('user@test.com');
    component.form.password().value.set('password123');
    expect(component.form().valid()).toBeTrue();
  });
});
