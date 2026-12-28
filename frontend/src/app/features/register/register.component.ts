import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { email, form, FormField, minLength, required, validate } from '@angular/forms/signals';
import { AuthService } from '../../core/services/auth.service';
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

const SPECIAL_CHAR_RE = /[!@#$%^&*(),.?":{}|<>]/;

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

  readonly model = signal<RegisterFormModel>({
    email: '',
    password: '',
    confirmPassword: '',
  });

  readonly form = form(this.model, (s) => {
    required(s.email, { message: 'Email is required' });
    email(s.email, { message: 'Please enter a valid email' });
    required(s.password, { message: 'Password is required' });
    minLength(s.password, 8, { message: 'Password must be at least 8 characters' });
    validate(s.password, ({ value }) => {
      const pw = value();
      if (!pw) return undefined;
      const missing =
        !/[A-Z]/.test(pw) || !/[a-z]/.test(pw) || !/[0-9]/.test(pw) || !SPECIAL_CHAR_RE.test(pw);
      return missing
        ? {
            kind: 'strength',
            message: 'Password must include uppercase, lowercase, number, and special character',
          }
        : undefined;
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

  protected readonly hasMinLength = computed(() => this.model().password.length >= 8);
  protected readonly hasUppercase = computed(() => /[A-Z]/.test(this.model().password));
  protected readonly hasLowercase = computed(() => /[a-z]/.test(this.model().password));
  protected readonly hasNumber = computed(() => /[0-9]/.test(this.model().password));
  protected readonly hasSpecialChar = computed(() => SPECIAL_CHAR_RE.test(this.model().password));
  protected readonly passwordsMatch = computed(
    () => this.model().password === this.model().confirmPassword,
  );

  onSubmit(event?: Event): void {
    event?.preventDefault();
    if (!this.passwordsMatch()) {
      this.error.set('Passwords do not match');
      return;
    }
    if (this.form().invalid()) {
      return;
    }

    this.isLoading.set(true);
    this.error.set('');

    const { email: userEmail, password } = this.model();
    const subscription = this.authService.register(userEmail, password).subscribe({
      next: () => {
        this.success.set(true);
        this.isLoading.set(false);
      },
      error: (err: Error) => {
        this.error.set(err.message || 'Registration failed. Please try again.');
        this.isLoading.set(false);
      },
    });

    this.destroyRef.onDestroy(() => {
      subscription.unsubscribe();
    });
  }
}
