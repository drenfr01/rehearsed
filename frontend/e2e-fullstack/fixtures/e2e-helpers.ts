import { expect, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import type { SessionResponse, TokenResponse } from '../../src/app/core/api';

export const API_BASE_URL = process.env['E2E_API_URL'] ?? 'http://127.0.0.1:8001';

export const E2E_ACCOUNTS = {
  admin: {
    email: 'admin.e2e@example.com',
    password: 'AdminPass123!',
  },
  teacherAlpha: {
    email: 'teacher.alpha.e2e@example.com',
    password: 'TeacherPass123!',
  },
  teacherBeta: {
    email: 'teacher.beta.e2e@example.com',
    password: 'TeacherPass123!',
  },
  pendingTeacher: {
    email: 'pending.teacher.e2e@example.com',
    password: 'PendingPass123!',
  },
} as const;

export interface ParsedSseEvent {
  event: string;
  data: Record<string, unknown>;
}

export function uniqueSuffix(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}

export async function loginThroughUi(page: Page, email: string, password: string): Promise<void> {
  await page.goto('/');
  await page.getByPlaceholder('teacher@example.com').fill(email);
  await page.getByPlaceholder('••••••••').fill(password);
  await page.getByRole('button', { name: /sign in/i }).click();
}

export async function loginAndExpectLanding(
  page: Page,
  email: string,
  password: string,
): Promise<void> {
  await loginThroughUi(page, email, password);
  await expect(page).toHaveURL(/\/app\/scenario-selection/, { timeout: 15000 });
}

export async function apiLoginAndCreateSession(
  request: APIRequestContext,
  email: string,
  password: string,
): Promise<{ userToken: string; sessionToken: string; sessionId: string }> {
  const loginRes = await request.post(`${API_BASE_URL}/api/v1/auth/login`, {
    form: { username: email, password, grant_type: 'password' },
  });
  expect(loginRes.status()).toBe(200);
  const loginBody = (await loginRes.json()) as TokenResponse;

  const sessionRes = await request.post(`${API_BASE_URL}/api/v1/auth/session`, {
    headers: { Authorization: `Bearer ${loginBody.access_token}` },
  });
  expect(sessionRes.status()).toBe(200);
  const sessionBody = (await sessionRes.json()) as SessionResponse;
  return {
    userToken: loginBody.access_token,
    sessionToken: sessionBody.token.access_token,
    sessionId: sessionBody.session_id,
  };
}

export async function selectMatOption(
  page: Page,
  scope: Locator,
  comboboxName: string | RegExp,
  optionName: string | RegExp,
): Promise<void> {
  await scope.getByRole('combobox', { name: comboboxName }).click();
  await page.getByRole('option', { name: optionName }).click();
}

export async function openRowEditDialog(page: Page, row: Locator): Promise<Locator> {
  await row.getByRole('button', { name: /^edit/i }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  return dialog;
}

export async function deleteRow(page: Page, row: Locator, confirm = true): Promise<void> {
  page.once('dialog', (dialog) => (confirm ? dialog.accept() : dialog.dismiss()));
  await row.getByRole('button', { name: /^delete/i }).click();
}

export function parseSseBody(rawBody: string): ParsedSseEvent[] {
  const events: ParsedSseEvent[] = [];
  for (const block of rawBody.trim().split(/\r?\n\r?\n/)) {
    const trimmed = block.trim();
    if (!trimmed || trimmed.startsWith(':')) {
      continue;
    }
    let eventName = '';
    const dataLines: string[] = [];
    for (const line of trimmed.split(/\r?\n/)) {
      if (line.startsWith('event:')) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (eventName && dataLines.length > 0) {
      events.push({
        event: eventName,
        data: JSON.parse(dataLines.join('\n')) as Record<string, unknown>,
      });
    }
  }
  return events;
}
