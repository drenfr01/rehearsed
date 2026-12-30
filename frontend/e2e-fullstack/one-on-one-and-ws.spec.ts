import { randomBytes } from 'node:crypto';
import http from 'node:http';
import { expect, test } from '@playwright/test';
import type {
  AgentResponse,
  ScenarioWithOwnerResponse,
  SessionSummaryFeedbackResponse,
} from '../src/app/core/api';
import {
  API_BASE_URL,
  E2E_ACCOUNTS,
  apiLoginAndCreateSession,
  bearerHeaders,
  deleteSimulationRunIfPresent,
  loginAndExpectLanding,
  selectMatOption,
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

test.describe('Full-Stack 1-on-1 Setup, Live WS Summary Feedback & Auth Guards', () => {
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

  test('runs 1-on-1 ADK Live WS exchange, generates unified summary feedback, and enforces cross-tenant 403', async ({
    page,
    request,
  }) => {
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

    let liveRunId: string | null = null;

    try {
      const scenarios = (await (
        await request.get(`${API_BASE_URL}/api/v1/scenario/get-all`, { headers: alphaHeaders })
      ).json()) as ScenarioWithOwnerResponse[];
      const linearSystems = scenarios.find((s) => s.name === 'Systems of Linear Equations');
      expect(linearSystems).toBeTruthy();

      const agents = (await (
        await request.get(`${API_BASE_URL}/api/v1/scenario/${linearSystems!.id}/agents`, {
          headers: alphaHeaders,
        })
      ).json()) as AgentResponse[];
      expect(agents.length).toBeGreaterThan(0);

      // Run a real setup-frame authenticated 1-on-1 WebSocket turn from the allowed frontend origin
      await page.goto('/');
      const wsBase = API_BASE_URL.replace(/^http/, 'ws');
      const liveExchange = await page.evaluate(
        async ({ baseUrl, token, scenarioId, agentId }) => {
          return new Promise<{ runId: string; receivedAudio: boolean; agentText: string }>(
            (resolve, reject) => {
              const ws = new WebSocket(`${baseUrl}/api/v1/gemini-live/ws`);
              ws.binaryType = 'arraybuffer';
              let runId = '';
              let receivedAudio = false;
              let agentText = '';
              const timer = setTimeout(() => {
                ws.close();
                reject(new Error('Timed out waiting for live WS turn'));
              }, 8000);

              ws.onopen = () => {
                ws.send(
                  JSON.stringify({
                    type: 'setup',
                    token,
                    scenario_id: scenarioId,
                    agent_id: agentId,
                  }),
                );
              };

              ws.onmessage = (event) => {
                if (event.data instanceof ArrayBuffer && event.data.byteLength > 0) {
                  receivedAudio = true;
                  return;
                }
                if (typeof event.data !== 'string') return;
                const msg = JSON.parse(event.data) as {
                  type: string;
                  run_id?: string;
                  text?: string;
                };
                if (msg.type === 'setup_complete' && msg.run_id) {
                  runId = msg.run_id;
                } else if (msg.type === 'transcript_agent' && msg.text) {
                  agentText = msg.text;
                } else if (msg.type === 'turn_complete' && runId) {
                  clearTimeout(timer);
                  ws.send(JSON.stringify({ type: 'end' }));
                  ws.close();
                  resolve({ runId, receivedAudio, agentText });
                }
              };

              ws.onerror = () => {
                clearTimeout(timer);
                reject(new Error('WebSocket error during live exchange'));
              };
            },
          );
        },
        {
          baseUrl: wsBase,
          token: alphaAuth.sessionToken,
          scenarioId: linearSystems!.id,
          agentId: agents[0].id,
        },
      );

      liveRunId = liveExchange.runId;
      expect(liveExchange.runId).toBeTruthy();
      expect(liveExchange.receivedAudio).toBe(true);
      expect(liveExchange.agentText).toContain('1-on-1 live mode');

      // Generate unified summary feedback from persisted ADK Live session events
      const summaryRes = await request.post(
        `${API_BASE_URL}/api/v1/sessions/${liveRunId}/summary-feedback`,
        { headers: alphaHeaders, data: {} },
      );
      expect(summaryRes.status()).toBe(200);
      const summaryBody = (await summaryRes.json()) as SessionSummaryFeedbackResponse;
      expect(typeof summaryBody.summary_feedback).toBe('object');
      if (typeof summaryBody.summary_feedback === 'object') {
        expect(summaryBody.summary_feedback.lesson_summary).toBeTruthy();
        expect(summaryBody.summary_feedback.celebration).toBeTruthy();
      }

      // Teacher Beta must receive 403 when requesting summary feedback for Alpha's 1-on-1 run
      const forbiddenRes = await request.post(
        `${API_BASE_URL}/api/v1/sessions/${liveRunId}/summary-feedback`,
        { headers: betaHeaders, data: {} },
      );
      expect(forbiddenRes.status()).toBe(403);
    } finally {
      await deleteSimulationRunIfPresent(request, alphaAuth.sessionToken, liveRunId);
    }
  });

  test('rejects disallowed WebSocket origins (403) and non-setup/invalid setup tokens (4001)', async ({
    page,
  }) => {
    const disallowedStatus = await probeWebsocketUpgradeStatus(
      '/api/v1/gemini-live/ws',
      'https://evil.example.com',
    );
    expect(disallowedStatus).toBe(403);

    // From the allowed frontend origin, non-setup first frames and invalid setup JWTs close with 4001
    await page.goto('/');
    const wsBase = API_BASE_URL.replace(/^http/, 'ws');
    const closeCodes = await page.evaluate(async (baseUrl: string) => {
      const sendAndGetCloseCode = (firstFrame: Record<string, unknown>) =>
        new Promise<number>((resolve, reject) => {
          const ws = new WebSocket(`${baseUrl}/api/v1/gemini-live/ws`);
          ws.onopen = () => ws.send(JSON.stringify(firstFrame));
          ws.onclose = (event) => resolve(event.code);
          ws.onerror = () => undefined;
          setTimeout(() => reject(new Error('Timed out waiting for WS close')), 5000);
        });
      const nonSetupCode = await sendAndGetCloseCode({ type: 'text', content: 'hi' });
      const invalidTokenCode = await sendAndGetCloseCode({
        type: 'setup',
        token: 'not-a-valid-jwt',
        scenario_id: 1,
        agent_id: 'a',
      });
      return { nonSetupCode, invalidTokenCode };
    }, wsBase);

    expect(closeCodes.nonSetupCode).toBe(4001);
    expect(closeCodes.invalidTokenCode).toBe(4001);
  });
});
