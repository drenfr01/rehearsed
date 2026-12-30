import { randomBytes } from 'node:crypto';
import http from 'node:http';
import { expect, test } from '@playwright/test';
import type {
  ScenarioAdminResponse,
  ScenarioWithOwnerResponse,
  SummaryFeedbackApiResponse,
} from '../src/app/core/api';
import {
  API_BASE_URL,
  E2E_ACCOUNTS,
  apiLoginAndCreateSession,
  bearerHeaders,
  loginAndExpectLanding,
  selectMatOption,
  uniqueSuffix,
} from './fixtures/e2e-helpers';

function probeWebsocketUpgradeStatus(path: string, origin: string): Promise<number> {
  const target = new URL(API_BASE_URL);
  return new Promise((resolve, reject) => {
    const req = http.request({
      hostname: target.hostname,
      port: Number(target.port || (target.protocol === 'https:' ? 443 : 80)),
      path,
      method: 'GET',
      headers: {
        Connection: 'Upgrade',
        Upgrade: 'websocket',
        'Sec-WebSocket-Version': '13',
        'Sec-WebSocket-Key': randomBytes(16).toString('base64'),
        Origin: origin,
      },
    });
    req.on('response', (res) => {
      res.resume();
      resolve(res.statusCode ?? 0);
    });
    req.on('upgrade', (_res, socket) => {
      socket.destroy();
      resolve(101);
    });
    req.on('error', reject);
    req.end();
  });
}

test.describe('Full-Stack 1-on-1 Setup, Summary Feedback & WebSocket Auth Guards', () => {
  test('loads real scenarios and students in /app/one-on-one-setup and enables Begin Conversation', async ({
    page,
  }) => {
    await loginAndExpectLanding(
      page,
      E2E_ACCOUNTS.teacherAlpha.email,
      E2E_ACCOUNTS.teacherAlpha.password,
    );
    await page.goto('/app/one-on-one-setup');

    await selectMatOption(
      page,
      page.locator('.setup-page'),
      'Scenario',
      'Systems of Linear Equations',
    );
    await expect(page.locator('.agent-card')).toHaveCount(3, { timeout: 10000 });

    const sageCard = page.locator('.agent-card').filter({ hasText: 'Sage' });
    await sageCard.click();
    await expect(sageCard).toHaveClass(/selected/);
    await expect(page.getByRole('button', { name: /begin conversation/i })).toBeEnabled();
  });

  test('generates live 1-on-1 summary feedback via stubbed genai_client and enforces cross-tenant 403', async ({
    request,
  }) => {
    const suffix = uniqueSuffix();
    const alphaAuth = await apiLoginAndCreateSession(
      request,
      E2E_ACCOUNTS.teacherAlpha.email,
      E2E_ACCOUNTS.teacherAlpha.password,
    );
    const betaAuth = await apiLoginAndCreateSession(
      request,
      E2E_ACCOUNTS.teacherBeta.email,
      E2E_ACCOUNTS.teacherBeta.password,
    );
    const alphaHeaders = bearerHeaders(alphaAuth.sessionToken);
    const betaHeaders = bearerHeaders(betaAuth.sessionToken);

    let privateScenarioId: number | null = null;

    try {
      const scenarios = (await (
        await request.get(`${API_BASE_URL}/api/v1/scenario/get-all`, { headers: alphaHeaders })
      ).json()) as ScenarioWithOwnerResponse[];
      const linearSystems = scenarios.find((s) => s.name === 'Systems of Linear Equations');
      expect(linearSystems).toBeTruthy();

      const summaryRes = await request.post(`${API_BASE_URL}/api/v1/gemini-live/summary-feedback`, {
        headers: alphaHeaders,
        data: {
          scenario_id: linearSystems!.id,
          transcript: [
            { role: 'user', text: 'Why do lines with different slopes intersect once?' },
            { role: 'agent', text: 'Because their rates of change are not equal.' },
          ],
        },
      });
      expect(summaryRes.status()).toBe(200);
      const summaryBody = (await summaryRes.json()) as SummaryFeedbackApiResponse;
      expect(typeof summaryBody.summary_feedback).toBe('object');
      if (typeof summaryBody.summary_feedback === 'object') {
        expect(summaryBody.summary_feedback.lesson_summary).toBeTruthy();
        expect(summaryBody.summary_feedback.celebration).toBeTruthy();
      }

      // Create private scenario for Alpha; Beta must receive 403 on 1-on-1 summary-feedback
      const privateRes = await request.post(`${API_BASE_URL}/api/v1/user-content/scenarios`, {
        headers: alphaHeaders,
        data: {
          name: `Live Private ${suffix}`,
          description: 'Private live scenario.',
          overview: 'Private overview.',
          system_instructions: 'Simulate 1-on-1 student.',
          initial_prompt: 'Hello!',
          teaching_objectives: 'Check access control.',
        },
      });
      expect(privateRes.status()).toBe(200);
      privateScenarioId = ((await privateRes.json()) as ScenarioAdminResponse).id;

      const forbiddenRes = await request.post(
        `${API_BASE_URL}/api/v1/gemini-live/summary-feedback`,
        {
          headers: betaHeaders,
          data: {
            scenario_id: privateScenarioId,
            transcript: [{ role: 'user', text: 'Trying to access private scenario' }],
          },
        },
      );
      expect(forbiddenRes.status()).toBe(403);
    } finally {
      if (privateScenarioId !== null) {
        await request.delete(`${API_BASE_URL}/api/v1/user-content/scenarios/${privateScenarioId}`, {
          headers: alphaHeaders,
        });
      }
    }
  });

  test('rejects disallowed WebSocket origins (403) and missing/invalid tokens (4001)', async ({
    page,
  }) => {
    const disallowedStatus = await probeWebsocketUpgradeStatus(
      '/api/v1/gemini-live/ws?token=invalid',
      'https://evil.example.com',
    );
    expect(disallowedStatus).toBe(403);

    // From the allowed frontend origin, missing and invalid tokens close with 4001
    await page.goto('/');
    const wsBase = API_BASE_URL.replace(/^http/, 'ws');
    const closeCodes = await page.evaluate(async (baseUrl: string) => {
      const connectAndGetCode = (url: string) =>
        new Promise<number>((resolve, reject) => {
          const ws = new WebSocket(url);
          ws.onclose = (event) => resolve(event.code);
          ws.onerror = () => undefined;
          setTimeout(() => reject(new Error(`Timed out waiting for close on ${url}`)), 5000);
        });
      const missingCode = await connectAndGetCode(`${baseUrl}/api/v1/gemini-live/ws`);
      const invalidCode = await connectAndGetCode(
        `${baseUrl}/api/v1/gemini-live/ws?token=not-a-valid-jwt`,
      );
      return { missingCode, invalidCode };
    }, wsBase);

    expect(closeCodes.missingCode).toBe(4001);
    expect(closeCodes.invalidCode).toBe(4001);
  });
});
