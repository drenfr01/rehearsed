import { expect, test } from '@playwright/test';
import {
  API_BASE_URL,
  E2E_ACCOUNTS,
  apiLoginAndCreateSession,
  bearerHeaders,
  deleteRow,
  deleteUserByEmailIfExists,
  expectAllForbidden,
  loginAndExpectLanding,
  loginThroughUi,
  openRowEditDialog,
  uniqueSuffix,
} from './fixtures/e2e-helpers';

test.describe('Full-Stack Auth, Registration, Approval & Admin User Lifecycle', () => {
  test('redirects unauthenticated routes, rejects bad credentials (401), pending accounts (403), and invalid Bearer tokens', async ({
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
      headers: bearerHeaders('not-a-valid-jwt'),
    });
    expect(unauthSessions.status()).toBe(401);
  });

  test('blocks duplicate email registration (400) and allows admin to reject a pending user', async ({
    browser,
    request,
  }) => {
    const pendingEmail = `e2e.reject.${uniqueSuffix()}@example.com`;
    const password = 'RejectPass1!';
    const adminAuth = await apiLoginAndCreateSession(
      request,
      E2E_ACCOUNTS.admin.email,
      E2E_ACCOUNTS.admin.password,
    );

    const teacherContext = await browser.newContext();
    const adminContext = await browser.newContext();
    const teacherPage = await teacherContext.newPage();
    const adminPage = await adminContext.newPage();

    try {
      await teacherPage.goto('/register');
      await teacherPage.getByLabel('Email').fill(pendingEmail);
      await teacherPage.getByLabel('Password', { exact: true }).fill(password);
      await teacherPage.getByLabel('Confirm Password', { exact: true }).fill(password);
      await teacherPage.getByRole('button', { name: /create account/i }).click();
      await expect(teacherPage.getByText('Registration Successful!')).toBeVisible();

      // Duplicate registration returns 400
      const dupRes = await request.post(`${API_BASE_URL}/api/v1/auth/register`, {
        data: { email: pendingEmail, password },
      });
      expect(dupRes.status()).toBe(400);

      // Admin rejects the pending user via /app/admin UI
      await loginAndExpectLanding(adminPage, E2E_ACCOUNTS.admin.email, E2E_ACCOUNTS.admin.password);
      await adminPage.goto('/app/admin');
      const pendingRow = adminPage.locator('.pending-card tr').filter({ hasText: pendingEmail });
      await expect(pendingRow).toBeVisible({ timeout: 10000 });

      adminPage.once('dialog', (dialog) => dialog.accept());
      await pendingRow.getByRole('button', { name: /reject/i }).click();
      await expect(adminPage.getByText(`User ${pendingEmail} rejected and deleted`)).toBeVisible();

      // Rejected user can no longer log in (401)
      await loginThroughUi(teacherPage, pendingEmail, password);
      await expect(teacherPage.locator('.error-message')).toContainText(
        /incorrect email or password/i,
      );
    } finally {
      await deleteUserByEmailIfExists(request, adminAuth.sessionToken, pendingEmail);
      await teacherContext.close();
      await adminContext.close();
    }
  });

  test('completes live registration, admin approval, Bearer propagation, session rotation, and admin edit/delete cleanup', async ({
    browser,
    request,
  }) => {
    const suffix = uniqueSuffix();
    const initialEmail = `e2e.teacher.${suffix}@example.com`;
    const renamedEmail = `e2e.teacher.renamed.${suffix}@example.com`;
    const newPassword = 'NewTeacherPass1!';
    const adminAuth = await apiLoginAndCreateSession(
      request,
      E2E_ACCOUNTS.admin.email,
      E2E_ACCOUNTS.admin.password,
    );

    const teacherContext = await browser.newContext();
    const adminContext = await browser.newContext();
    const teacherPage = await teacherContext.newPage();
    const adminPage = await adminContext.newPage();

    try {
      await test.step('Register new user and confirm 403 before approval', async () => {
        await teacherPage.goto('/register');
        await teacherPage.getByLabel('Email').fill(initialEmail);
        await teacherPage.getByLabel('Password', { exact: true }).fill(newPassword);
        await teacherPage.getByLabel('Confirm Password', { exact: true }).fill(newPassword);
        await teacherPage.getByRole('button', { name: /create account/i }).click();
        await expect(teacherPage.getByText('Registration Successful!')).toBeVisible();

        await loginThroughUi(teacherPage, initialEmail, newPassword);
        await expect(teacherPage.locator('.error-message')).toContainText(
          /pending admin approval/i,
        );
      });

      await test.step('Approve user via Admin Dashboard', async () => {
        await loginAndExpectLanding(
          adminPage,
          E2E_ACCOUNTS.admin.email,
          E2E_ACCOUNTS.admin.password,
        );
        await expect(adminPage.getByRole('link', { name: /admin dashboard/i })).toBeVisible();
        await adminPage.getByRole('link', { name: /admin dashboard/i }).click();
        await expect(adminPage).toHaveURL(/\/app\/admin$/);

        const pendingRow = adminPage.locator('.pending-card tr').filter({ hasText: initialEmail });
        await expect(pendingRow).toBeVisible({ timeout: 10000 });
        await pendingRow.getByRole('button', { name: /approve/i }).click();
        await expect(
          adminPage.getByText(`User ${initialEmail} approved successfully`),
        ).toBeVisible();
      });

      await test.step('Verify real Bearer header propagation, 403 on admin routes, rotation, and logout', async () => {
        const scenariosAuthHeaders: string[] = [];
        teacherPage.on('request', (req) => {
          if (req.url().includes('/api/v1/scenario/get-all')) {
            const auth = req.headers()['authorization'];
            if (auth) scenariosAuthHeaders.push(auth);
          }
        });

        await loginAndExpectLanding(teacherPage, initialEmail, newPassword);
        await expect(teacherPage.getByRole('link', { name: /admin dashboard/i })).toBeHidden();
        await expect(
          teacherPage.getByRole('heading', { name: 'Systems of Linear Equations' }),
        ).toBeVisible();

        const initialToken = await teacherPage.evaluate(() => localStorage.getItem('token'));
        expect(initialToken).toBeTruthy();
        expect(scenariosAuthHeaders.length).toBeGreaterThanOrEqual(1);
        expect(scenariosAuthHeaders[0]).toBe(`Bearer ${initialToken}`);

        await expectAllForbidden(request, initialToken!, [
          { method: 'get', path: '/api/v1/admin/users' },
          { method: 'get', path: '/api/v1/llm-config' },
        ]);

        await teacherPage.getByRole('link', { name: /my content/i }).click();
        await expect(teacherPage).toHaveURL(/\/app\/my-content$/);

        await teacherPage.getByRole('button', { name: /new session/i }).click();
        await expect(teacherPage).toHaveURL(/\/app\/scenario-selection/);
        const rotatedToken = await teacherPage.evaluate(() => localStorage.getItem('token'));
        expect(rotatedToken).toBeTruthy();
        expect(rotatedToken).not.toBe(initialToken);

        await teacherPage.getByRole('button', { name: /logout/i }).click();
        await expect(teacherPage).toHaveURL(/\/$/);
        expect(await teacherPage.evaluate(() => localStorage.getItem('token'))).toBeNull();
      });

      await test.step('Admin edits and deletes user (cascading active auth sessions)', async () => {
        const userRow = adminPage.locator('.users-table tr').filter({ hasText: initialEmail });
        await expect(userRow).toBeVisible({ timeout: 10000 });

        const editDialog = await openRowEditDialog(adminPage, userRow);
        await editDialog.getByLabel('Email').fill(renamedEmail);
        await editDialog.getByRole('button', { name: /save changes/i }).click();
        await expect(adminPage.getByText('User updated successfully')).toBeVisible();

        const renamedRow = adminPage.locator('.users-table tr').filter({ hasText: renamedEmail });
        await expect(renamedRow).toBeVisible();

        await deleteRow(adminPage, renamedRow, true);
        await expect(adminPage.getByText('User deleted successfully')).toBeVisible();
        await expect(renamedRow).toHaveCount(0);

        // Deleted user can no longer authenticate
        await loginThroughUi(teacherPage, renamedEmail, newPassword);
        await expect(teacherPage.locator('.error-message')).toContainText(
          /incorrect email or password/i,
        );
      });
    } finally {
      await deleteUserByEmailIfExists(request, adminAuth.sessionToken, initialEmail);
      await deleteUserByEmailIfExists(request, adminAuth.sessionToken, renamedEmail);
      await teacherContext.close();
      await adminContext.close();
    }
  });
});
