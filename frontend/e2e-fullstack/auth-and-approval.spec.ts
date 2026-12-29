import { expect, test } from '@playwright/test';
import {
  API_BASE_URL,
  E2E_ACCOUNTS,
  loginAndExpectLanding,
  loginThroughUi,
  uniqueSuffix,
} from './fixtures/e2e-helpers';

test.describe('Full-Stack Auth, Registration, Approval & Real Auth Headers', () => {
  test('redirects unauthenticated routes, rejects bad credentials (401) and pending accounts (403)', async ({
    page,
    request,
  }) => {
    await page.goto('/app/admin');
    await expect(page).toHaveURL(/\/$/);

    await page.goto('/app/scenario-selection');
    await expect(page).toHaveURL(/\/$/);

    // Invalid password against real bcrypt hash in Postgres
    await loginThroughUi(page, E2E_ACCOUNTS.teacherAlpha.email, 'WrongPassword99!');
    await expect(page).toHaveURL(/\/$/);
    await expect(page.locator('.error-message')).toContainText(/incorrect email or password/i);
    expect(await page.evaluate(() => localStorage.getItem('token'))).toBeNull();

    // Seeded unapproved account returns real 403
    await loginThroughUi(
      page,
      E2E_ACCOUNTS.pendingTeacher.email,
      E2E_ACCOUNTS.pendingTeacher.password,
    );
    await expect(page).toHaveURL(/\/$/);
    await expect(page.locator('.error-message')).toContainText(/pending admin approval/i);
    expect(await page.evaluate(() => localStorage.getItem('token'))).toBeNull();

    // Invalid Bearer token rejected uniformly with 401 on live FastAPI
    const unauthSessions = await request.get(`${API_BASE_URL}/api/v1/sessions`, {
      headers: { Authorization: 'Bearer not-a-valid-jwt' },
    });
    expect(unauthSessions.status()).toBe(401);
  });

  test('completes live registration, admin approval, real Bearer header propagation, session rotation, and logout', async ({
    browser,
    request,
  }) => {
    const newEmail = `e2e.teacher.${uniqueSuffix()}@example.com`;
    const newPassword = 'NewTeacherPass1!';

    const teacherContext = await browser.newContext();
    const adminContext = await browser.newContext();
    const teacherPage = await teacherContext.newPage();
    const adminPage = await adminContext.newPage();

    try {
      // 1. Register a brand-new user through the real Angular UI -> Postgres
      await teacherPage.goto('/register');
      await teacherPage.getByLabel('Email').fill(newEmail);
      await teacherPage.getByLabel('Password', { exact: true }).fill(newPassword);
      await teacherPage.getByLabel('Confirm Password', { exact: true }).fill(newPassword);
      await teacherPage.getByRole('button', { name: /create account/i }).click();
      await expect(teacherPage.getByText('Registration Successful!')).toBeVisible();

      // 2. Verify newly registered user is blocked by 403 before approval
      await loginThroughUi(teacherPage, newEmail, newPassword);
      await expect(teacherPage.locator('.error-message')).toContainText(/pending admin approval/i);

      // 3. Admin logs in with real JWT and approves the new user via /app/admin
      await loginAndExpectLanding(adminPage, E2E_ACCOUNTS.admin.email, E2E_ACCOUNTS.admin.password);
      await expect(adminPage.getByRole('link', { name: /admin dashboard/i })).toBeVisible();
      await adminPage.getByRole('link', { name: /admin dashboard/i }).click();
      await expect(adminPage).toHaveURL(/\/app\/admin$/);

      const pendingRow = adminPage.locator('.pending-card tr').filter({ hasText: newEmail });
      await expect(pendingRow).toBeVisible({ timeout: 10000 });
      await pendingRow.getByRole('button', { name: /approve/i }).click();
      await expect(adminPage.getByText(`User ${newEmail} approved successfully`)).toBeVisible();

      // 4. Approved teacher logs in and sends real Bearer session token on API calls
      const scenariosAuthHeaders: string[] = [];
      teacherPage.on('request', (req) => {
        if (req.url().includes('/api/v1/scenario/get-all')) {
          const auth = req.headers()['authorization'];
          if (auth) scenariosAuthHeaders.push(auth);
        }
      });

      await loginAndExpectLanding(teacherPage, newEmail, newPassword);
      await expect(teacherPage.getByRole('link', { name: /admin dashboard/i })).toBeHidden();
      await expect(
        teacherPage.getByRole('heading', { name: 'Systems of Linear Equations' }),
      ).toBeVisible();

      const initialSessionToken = await teacherPage.evaluate(() => localStorage.getItem('token'));
      expect(initialSessionToken).toBeTruthy();
      expect(scenariosAuthHeaders.length).toBeGreaterThanOrEqual(1);
      expect(scenariosAuthHeaders[0]).toBe(`Bearer ${initialSessionToken}`);

      // Non-admin real session token must receive 403 on admin and llm-config routes
      const adminUsersRes = await request.get(`${API_BASE_URL}/api/v1/admin/users`, {
        headers: { Authorization: `Bearer ${initialSessionToken}` },
      });
      expect(adminUsersRes.status()).toBe(403);

      const llmConfigRes = await request.get(`${API_BASE_URL}/api/v1/llm-config`, {
        headers: { Authorization: `Bearer ${initialSessionToken}` },
      });
      expect(llmConfigRes.status()).toBe(403);

      // 5. Rotate session via New Session button and verify new real JWT persisted
      await teacherPage.getByRole('link', { name: /my content/i }).click();
      await expect(teacherPage).toHaveURL(/\/app\/my-content$/);

      await teacherPage.getByRole('button', { name: /new session/i }).click();
      await expect(teacherPage).toHaveURL(/\/app\/scenario-selection/);
      const rotatedToken = await teacherPage.evaluate(() => localStorage.getItem('token'));
      expect(rotatedToken).toBeTruthy();
      expect(rotatedToken).not.toBe(initialSessionToken);

      // 6. Logout clears tokens and redirects to login
      await teacherPage.getByRole('button', { name: /logout/i }).click();
      await expect(teacherPage).toHaveURL(/\/$/);
      expect(await teacherPage.evaluate(() => localStorage.getItem('token'))).toBeNull();
    } finally {
      // Clean up created user via admin UI/API
      await teacherContext.close();
      await adminContext.close();
    }
  });
});
