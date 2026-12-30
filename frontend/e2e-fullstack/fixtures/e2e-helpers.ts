import { expect, type APIRequestContext, type Locator, type Page } from '@playwright/test';
import type { SessionResponse, TokenResponse, UserResponse } from '../../src/app/core/api';

export { deleteRow, openRowEditDialog, selectMatOption } from '../../e2e/fixtures/ui-helpers';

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

export interface ScenarioFormFields {
  name: string;
  description: string;
  overview: string;
  systemInstructions: string;
  initialPrompt: string;
  teachingObjectives: string;
}

export interface ForbiddenCheck {
  method: 'get' | 'post' | 'put' | 'delete';
  path: string;
  data?: Record<string, unknown>;
}

export function uniqueSuffix(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}

export function bearerHeaders(token: string): Record<string, string> {
  return { Authorization: `Bearer ${token}` };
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
    headers: bearerHeaders(loginBody.access_token),
  });
  expect(sessionRes.status()).toBe(200);
  const sessionBody = (await sessionRes.json()) as SessionResponse;
  return {
    userToken: loginBody.access_token,
    sessionToken: sessionBody.token.access_token,
    sessionId: sessionBody.session_id,
  };
}

export async function fillScenarioForm(form: Locator, fields: ScenarioFormFields): Promise<void> {
  await form.getByLabel('Name').fill(fields.name);
  await form.getByLabel('Description').fill(fields.description);
  await form.getByLabel('Overview').fill(fields.overview);
  await form.getByLabel('System Instructions').fill(fields.systemInstructions);
  await form.getByLabel('Initial Prompt').fill(fields.initialPrompt);
  await form.getByLabel('Teaching Objectives').fill(fields.teachingObjectives);
}

export async function expectAllForbidden(
  request: APIRequestContext,
  token: string,
  checks: readonly ForbiddenCheck[],
): Promise<void> {
  const headers = bearerHeaders(token);
  for (const check of checks) {
    const url = `${API_BASE_URL}${check.path}`;
    const res =
      check.data !== undefined
        ? await request[check.method](url, { headers, data: check.data })
        : await request[check.method](url, { headers });
    expect(res.status(), `${check.method.toUpperCase()} ${check.path} should return 403`).toBe(403);
  }
}

export async function startClassroomForScenario(page: Page, scenarioName: string): Promise<void> {
  const card = page.locator('.scenario-card').filter({ hasText: scenarioName }).first();
  await expect(card).toBeVisible();
  await card.getByRole('button', { name: /view details/i }).click();
  await expect(page).toHaveURL(/\/app\/scenario-overview/);
  await page.getByRole('button', { name: /begin simulation/i }).click();
  await expect(page).toHaveURL(/\/app\/classroom/);
  await expect(page.locator('.assistant-bubble')).toHaveCount(1, { timeout: 15000 });
}

export async function installMockVoiceRecorder(page: Page): Promise<void> {
  await page.addInitScript(() => {
    class MockMediaRecorder {
      static isTypeSupported(): boolean {
        return true;
      }

      state: 'inactive' | 'recording' = 'inactive';
      ondataavailable: ((event: { data: Blob }) => void) | null = null;
      onstop: (() => void) | null = null;
      private readonly mimeType: string;

      constructor(_stream: MediaStream, options?: { mimeType?: string }) {
        this.mimeType = options?.mimeType ?? 'audio/webm';
      }

      start(): void {
        this.state = 'recording';
      }

      stop(): void {
        if (this.state === 'inactive') return;
        this.state = 'inactive';
        const chunk = new Blob([new Uint8Array([0x1a, 0x45, 0xdf, 0xa3, 0x01, 0x02])], {
          type: this.mimeType,
        });
        this.ondataavailable?.({ data: chunk });
        this.onstop?.();
      }
    }

    const fakeStream = {
      getTracks: () => [{ stop: () => undefined }],
    };

    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: () => Promise.resolve(fakeStream),
      },
    });
    Object.defineProperty(window, 'MediaRecorder', {
      configurable: true,
      writable: true,
      value: MockMediaRecorder,
    });
  });
}

export async function deleteUserByEmailIfExists(
  request: APIRequestContext,
  adminToken: string,
  email: string,
): Promise<void> {
  const headers = bearerHeaders(adminToken);
  const res = await request.get(`${API_BASE_URL}/api/v1/admin/users`, { headers });
  if (res.status() !== 200) return;
  const users = (await res.json()) as UserResponse[];
  const target = users.find((u) => u.email === email);
  if (target) {
    await request.delete(`${API_BASE_URL}/api/v1/admin/users/${target.id}`, { headers });
  }
}

export async function deleteSimulationRunIfPresent(
  request: APIRequestContext,
  token: string,
  runId: string | null,
): Promise<void> {
  if (!runId) return;
  await request.delete(`${API_BASE_URL}/api/v1/sessions/${runId}`, {
    headers: bearerHeaders(token),
  });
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
