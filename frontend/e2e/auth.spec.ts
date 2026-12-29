import { expect, test } from '@playwright/test';
import type { RegistrationResponse } from '../src/app/core/api';
import {
  blockUnmockedApiRoutes,
  fulfillJson,
  loginThroughUi,
  makeScenario,
  makeSessionResponse,
  makeTokenResponse,
  mockAuthRoutes,
} from './fixtures/api-mocks';

test.describe('Authentication, Registration & Guards', () => {
  test.beforeEach(async ({ page }) => {
    await blockUnmockedApiRoutes(page);
  });

  test('validates login form inputs client-side before submission', async ({ page }) => {
    await page.goto('/');

    const submitButton = page.getByRole('button', { name: /sign in/i });
    const emailInput = page.getByPlaceholder('teacher@example.com');
    const passwordInput = page.getByPlaceholder('••••••••');

    await expect(submitButton).toBeDisabled();

    await emailInput.fill('not-an-email');
    await emailInput.blur();
    await expect(page.getByText('Please enter a valid email')).toBeVisible();

    await passwordInput.fill('12345');
    await passwordInput.blur();
    await expect(page.getByText('Password must be at least 6 characters')).toBeVisible();
    await expect(submitButton).toBeDisabled();

    await emailInput.fill('teacher@example.com');
    await passwordInput.fill('ValidPassword123!');
    await expect(submitButton).toBeEnabled();
  });

  test('shows backend detail and keeps tokens unset on 401 invalid credentials without creating session', async ({
    page,
  }) => {
    let sessionCalled = false;

    await page.route('**/api/v1/auth/login', async (route) => {
      await fulfillJson(route, { detail: 'Incorrect email or password' }, 401);
    });
    await page.route('**/api/v1/auth/session', async (route) => {
      sessionCalled = true;
      await fulfillJson(route, makeSessionResponse(false));
    });

    await loginThroughUi(page, 'teacher@example.com', 'WrongPassword1!');

    await expect(page).toHaveURL(/\/$/);
    await expect(page.locator('.error-message')).toContainText('Incorrect email or password');
    expect(sessionCalled).toBe(false);

    const tokens = await page.evaluate(() => ({
      token: localStorage.getItem('token'),
      userToken: localStorage.getItem('userToken'),
    }));
    expect(tokens.token).toBeNull();
    expect(tokens.userToken).toBeNull();
  });

  test('shows backend detail and keeps tokens unset on 403 pending approval response', async ({
    page,
  }) => {
    let sessionCalled = false;

    await page.route('**/api/v1/auth/login', async (route) => {
      await fulfillJson(route, { detail: 'Account is pending admin approval' }, 403);
    });
    await page.route('**/api/v1/auth/session', async (route) => {
      sessionCalled = true;
      await fulfillJson(route, makeSessionResponse(false));
    });

    await loginThroughUi(page, 'pending@example.com', 'ValidPassword123!');

    await expect(page).toHaveURL(/\/$/);
    await expect(page.locator('.error-message')).toContainText('Account is pending admin approval');
    expect(sessionCalled).toBe(false);

    const tokens = await page.evaluate(() => ({
      token: localStorage.getItem('token'),
      userToken: localStorage.getItem('userToken'),
    }));
    expect(tokens.token).toBeNull();
    expect(tokens.userToken).toBeNull();
  });

  test('clears stored tokens and stays on login when session creation fails', async ({ page }) => {
    await page.route('**/api/v1/auth/login', async (route) => {
      await fulfillJson(route, makeTokenResponse(false));
    });
    await page.route('**/api/v1/auth/session', async (route) => {
      await fulfillJson(route, { detail: 'Session creation failed' }, 500);
    });

    await loginThroughUi(page, 'teacher@example.com', 'ValidPassword123!');

    await expect(page).toHaveURL(/\/$/);
    await expect(page.locator('.error-message')).toContainText('Session creation failed');

    const tokens = await page.evaluate(() => ({
      token: localStorage.getItem('token'),
      userToken: localStorage.getItem('userToken'),
    }));
    expect(tokens.token).toBeNull();
    expect(tokens.userToken).toBeNull();
  });

  test('validates registration form, handles 400 duplicate email, and succeeds on 201', async ({
    page,
  }) => {
    let attempt = 0;

    await page.route('**/api/v1/auth/register', async (route) => {
      attempt += 1;
      if (attempt === 1) {
        await fulfillJson(route, { detail: 'Email already registered' }, 400);
        return;
      }
      const response: RegistrationResponse = {
        email: 'newteacher@example.com',
        message: 'Registration successful. Pending admin approval.',
      };
      await fulfillJson(route, response, 201);
    });

    await page.goto('/');
    await page.getByRole('link', { name: /create one/i }).click();
    await expect(page).toHaveURL(/\/register$/);

    const submitButton = page.getByRole('button', { name: /create account/i });
    const emailInput = page.getByLabel('Email');
    const passwordInput = page.getByLabel('Password', { exact: true });
    const confirmInput = page.getByLabel('Confirm Password', { exact: true });

    await emailInput.fill('newteacher@example.com');
    await passwordInput.fill('weakpass');
    await confirmInput.fill('different');
    await confirmInput.blur();

    await expect(page.locator('.password-match-indicator')).toContainText('Passwords do not match');
    await expect(
      page.locator('mat-error').filter({ hasText: 'Passwords do not match' }),
    ).toBeVisible();
    await expect(submitButton).toBeDisabled();

    await passwordInput.fill('StrongPass1!');
    await confirmInput.fill('StrongPass1!');
    await expect(page.getByText('Passwords match')).toBeVisible();
    await expect(submitButton).toBeEnabled();

    await submitButton.click();
    await expect(page.locator('.error-message')).toContainText('Email already registered');
    await expect(emailInput).toHaveValue('newteacher@example.com');

    await submitButton.click();
    await expect(page.getByText('Registration Successful!')).toBeVisible();

    await page.getByRole('link', { name: /back to login/i }).click();
    await expect(page).toHaveURL(/\/$/);
  });

  test('redirects unauthenticated access from protected routes and handles 401 logout', async ({
    page,
  }) => {
    await page.goto('/app/admin');
    await expect(page).toHaveURL(/\/$/);

    await mockAuthRoutes(page, { isAdmin: false, scenarios: [makeScenario()] });
    await page.route('**/api/v1/scenario/get-all', async (route) => {
      await fulfillJson(route, { detail: 'Token expired' }, 401);
    });

    const scenarios401Promise = page.waitForResponse(
      (res) => res.url().includes('/api/v1/scenario/get-all') && res.status() === 401,
    );
    await loginThroughUi(page, 'teacher@example.com', 'ValidPassword123!');
    await scenarios401Promise;

    await expect(page).toHaveURL(/\/$/);
    const tokens = await page.evaluate(() => ({
      token: localStorage.getItem('token'),
      userToken: localStorage.getItem('userToken'),
    }));
    expect(tokens.token).toBeNull();
    expect(tokens.userToken).toBeNull();
  });

  test('uses userToken for session creation, session token for API calls, and rotates token on New Session', async ({
    page,
  }) => {
    const sessionAuthHeaders: Array<string | undefined> = [];
    const scenariosAuthHeaders: Array<string | undefined> = [];

    await mockAuthRoutes(page, {
      isAdmin: false,
      onSessionRequest: (header) => sessionAuthHeaders.push(header),
      onScenariosRequest: (header) => scenariosAuthHeaders.push(header),
    });

    await loginThroughUi(page, 'teacher@example.com', 'ValidPassword123!');
    await expect(page).toHaveURL(/\/app\/scenario-selection/);

    const initialTokens = await page.evaluate(() => ({
      userToken: localStorage.getItem('userToken'),
      token: localStorage.getItem('token'),
    }));
    expect(initialTokens.userToken).toBeTruthy();
    expect(initialTokens.token).toBeTruthy();
    expect(initialTokens.token).not.toBe(initialTokens.userToken);
    expect(sessionAuthHeaders[0]).toBe(`Bearer ${initialTokens.userToken}`);
    expect(scenariosAuthHeaders[0]).toBe(`Bearer ${initialTokens.token}`);

    await page.getByRole('link', { name: /my content/i }).click();
    await expect(page).toHaveURL(/\/app\/my-content$/);

    await page.getByRole('button', { name: /new session/i }).click();
    await expect(page).toHaveURL(/\/app\/scenario-selection/);

    const rotatedTokens = await page.evaluate(() => ({
      userToken: localStorage.getItem('userToken'),
      token: localStorage.getItem('token'),
    }));
    expect(rotatedTokens.userToken).toBe(initialTokens.userToken);
    expect(rotatedTokens.token).toBeTruthy();
    expect(rotatedTokens.token).not.toBe(initialTokens.token);
    expect(sessionAuthHeaders[1]).toBe(`Bearer ${initialTokens.userToken}`);
    expect(scenariosAuthHeaders[1]).toBe(`Bearer ${rotatedTokens.token}`);
  });

  test('hides Admin Dashboard link for non-admin, shows it for admin JWT, and preserves state across reload', async ({
    page,
  }) => {
    await mockAuthRoutes(page, { isAdmin: false });
    await loginThroughUi(page, 'teacher@example.com', 'ValidPassword123!');
    await expect(page).toHaveURL(/\/app\/scenario-selection/);
    await expect(page.getByRole('link', { name: /admin dashboard/i })).toBeHidden();

    await page.reload();
    await expect(page).toHaveURL(/\/app\/scenario-selection/);
    await expect(page.getByRole('link', { name: /admin dashboard/i })).toBeHidden();

    await page.getByRole('button', { name: /logout/i }).click();
    await expect(page).toHaveURL(/\/$/);

    await page.unrouteAll({ behavior: 'ignoreErrors' });
    await mockAuthRoutes(page, { isAdmin: true });
    await loginThroughUi(page, 'admin@example.com', 'AdminPassword123!');
    await expect(page).toHaveURL(/\/app\/scenario-selection/);
    await expect(page.getByRole('link', { name: /admin dashboard/i })).toBeVisible();

    await page.reload();
    await expect(page).toHaveURL(/\/app\/scenario-selection/);
    await expect(page.getByRole('link', { name: /admin dashboard/i })).toBeVisible();
  });
});
