import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { email, form, FormField, minLength, required, validate } from '@angular/forms/signals';
import { AuthService } from '../../core/services/auth.service';
import { extractHttpErrorMessage } from '../../core/utils/http-error.util';
import { RouterLink } from '@angular/router';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatIconModule } from '@angular/material/icon';

interface RegisterFormModel {
  email: string;
  password: string;
  confirmPassword: string;
}

const MIN_PASSWORD_LENGTH = 8;
const UPPERCASE_RE = /[A-Z]/;
const LOWERCASE_RE = /[a-z]/;
const NUMBER_RE = /[0-9]/;
const SPECIAL_CHAR_RE = /[!@#$%^&*(),.?":{}|<>]/;

function meetsPasswordComplexity(pw: string): boolean {
  return (
    UPPERCASE_RE.test(pw) && LOWERCASE_RE.test(pw) && NUMBER_RE.test(pw) && SPECIAL_CHAR_RE.test(pw)
  );
}

@Component({
  selector: 'app-register',
  imports: [
    FormField,
    MatFormFieldModule,
    MatInputModule,
    MatButtonModule,
    MatProgressSpinnerModule,
    MatIconModule,
    RouterLink,
  ],
  templateUrl: './register.html',
  styleUrl: './register.css',
})
export class Register {
  private readonly authService = inject(AuthService);
  private readonly destroyRef = inject(DestroyRef);

  protected readonly isLoading = signal(false);
  protected readonly success = signal(false);
  protected readonly error = signal<string>('');

  private readonly model = signal<RegisterFormModel>({
    email: '',
    password: '',
    confirmPassword: '',
  });

  protected readonly form = form(this.model, (s) => {
    required(s.email, { message: 'Email is required' });
    email(s.email, { message: 'Please enter a valid email' });
    required(s.password, { message: 'Password is required' });
    minLength(s.password, MIN_PASSWORD_LENGTH, {
      message: 'Password must be at least 8 characters',
    });
    validate(s.password, ({ value }) => {
      const pw = value();
      if (!pw || pw.length < MIN_PASSWORD_LENGTH) return undefined;
      return meetsPasswordComplexity(pw)
        ? undefined
        : {
            kind: 'strength',
            message: 'Password must include uppercase, lowercase, number, and special character',
          };
    });
    required(s.confirmPassword, { message: 'Please confirm your password' });
    validate(s.confirmPassword, ({ value, valueOf }) => {
      const confirm = value();
      if (!confirm) return undefined;
      return confirm !== valueOf(s.password)
        ? { kind: 'mismatch', message: 'Passwords do not match' }
        : undefined;
    });
  });

  protected readonly hasMinLength = computed(
    () => this.model().password.length >= MIN_PASSWORD_LENGTH,
  );
  protected readonly hasUppercase = computed(() => UPPERCASE_RE.test(this.model().password));
  protected readonly hasLowercase = computed(() => LOWERCASE_RE.test(this.model().password));
  protected readonly hasNumber = computed(() => NUMBER_RE.test(this.model().password));
  protected readonly hasSpecialChar = computed(() => SPECIAL_CHAR_RE.test(this.model().password));
  protected readonly passwordsMatch = computed(
    () => this.model().password === this.model().confirmPassword,
  );

  protected onSubmit(event?: Event): void {
    event?.preventDefault();
    if (this.isLoading() || this.form().invalid()) {
      return;
    }

    this.isLoading.set(true);
    this.error.set('');

    const { email: userEmail, password } = this.model();
    this.authService
      .register(userEmail, password)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.success.set(true);
          this.isLoading.set(false);
        },
        error: (err: unknown) => {
          this.error.set(extractHttpErrorMessage(err, 'Registration failed. Please try again.'));
          this.isLoading.set(false);
        },
      });
  }
}
