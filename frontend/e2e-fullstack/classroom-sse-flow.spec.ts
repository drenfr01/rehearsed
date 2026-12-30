import { expect, test } from '@playwright/test';
import type {
  AgentPersonalityResponse,
  ScenarioAdminResponse,
  SessionMessagesResponse,
  SessionSummaryFeedbackResponse,
  SimulationSessionResponse,
} from '../src/app/core/api';
import {
  API_BASE_URL,
  E2E_ACCOUNTS,
  apiLoginAndCreateSession,
  bearerHeaders,
  deleteRow,
  deleteSimulationRunIfPresent,
  installMockVoiceRecorder,
  loginAndExpectLanding,
  parseSseBody,
  startClassroomForScenario,
  uniqueSuffix,
} from './fixtures/e2e-helpers';

test.describe('Full-Stack Classroom SSE, ADK Persistence, Voice & Degradation', () => {
  test('runs multi-turn SSE (vocative + LLM-routed), survives reload, replays idempotently, summarizes, and deletes run', async ({
    page,
    request,
  }) => {
    const turnRequests: Array<{ turn_id: string; teacher_text?: string }> = [];
    page.on('request', (req) => {
      if (req.method() === 'POST' && /\/api\/v1\/sessions\/[^/]+\/turn$/.test(req.url())) {
        const body = req.postDataJSON() as { turn_id: string; teacher_text?: string } | null;
        if (body) turnRequests.push(body);
      }
    });

    let runId: string | null = null;
    let sessionToken: string | null = null;

    try {
      await loginAndExpectLanding(
        page,
        E2E_ACCOUNTS.teacherAlpha.email,
        E2E_ACCOUNTS.teacherAlpha.password,
      );

      await test.step('Inspect Scenario Overview and start Turn 1 SSE', async () => {
        const scenarioCard = page
          .locator('.scenario-card')
          .filter({ hasText: 'Systems of Linear Equations' })
          .first();
        await expect(scenarioCard).toBeVisible();
        await scenarioCard.getByRole('button', { name: /view details/i }).click();
        await expect(page).toHaveURL(/\/app\/scenario-overview/);

        await expect(page.getByText('3 students')).toBeVisible();
        for (const studentName of ['Ash', 'Sage', 'Puck']) {
          await expect(page.locator('.student-name', { hasText: studentName })).toBeVisible();
        }

        await page.getByRole('button', { name: /begin simulation/i }).click();
        await expect(page).toHaveURL(/\/app\/classroom/);
        await expect(page.locator('.assistant-bubble')).toHaveCount(1, { timeout: 15000 });
        await expect(page.locator('.assistant-bubble').first()).toContainText('different slopes');
        await expect(page.locator('.feedback-item:not(.feedback-pending-item)')).toHaveCount(1, {
          timeout: 15000,
        });
        await expect(page.locator('.assistant-bubble .inline-audio-button').first()).toBeVisible();
      });

      const input = page.getByPlaceholder('Type your response or question to the students...');

      await test.step('Turn 2: direct vocative fast-path to Sage', async () => {
        await input.fill("Sage, how is your equation different from Ash's?");
        await page.getByRole('button', { name: /^submit$/i }).click();

        await expect(page.locator('.assistant-bubble')).toHaveCount(2, { timeout: 15000 });
        await expect(page.locator('.student-name-label').nth(1)).toHaveText('Sage');
        await expect(page.locator('.assistant-bubble').nth(1)).toContainText(
          "different from Ash's",
        );
        await expect(page.locator('.feedback-item:not(.feedback-pending-item)')).toHaveCount(2, {
          timeout: 15000,
        });
      });

      await test.step('Turn 3: open-ended prompt exercises Decisions API routing to unspoken student Puck', async () => {
        await input.fill('Can someone else explain whether the y-intercept must match?');
        await page.getByRole('button', { name: /^submit$/i }).click();

        await expect(page.locator('.assistant-bubble')).toHaveCount(3, { timeout: 15000 });
        await expect(page.locator('.student-name-label').nth(2)).toHaveText('Puck');
        await expect(page.locator('.assistant-bubble').nth(2)).toContainText('y-intercept');
        await expect(page.locator('.feedback-item:not(.feedback-pending-item)')).toHaveCount(3, {
          timeout: 15000,
        });
      });

      await test.step('Reload classroom and confirm persistence with no audio_base64 in localStorage', async () => {
        const storageSnapshot = await page.evaluate(() => ({
          runId: localStorage.getItem('chat_active_run_id'),
          token: localStorage.getItem('token'),
          messagesRaw: localStorage.getItem('chat_graph_messages'),
        }));
        expect(storageSnapshot.runId).toBeTruthy();
        expect(storageSnapshot.token).toBeTruthy();
        expect(storageSnapshot.messagesRaw).toBeTruthy();
        expect(storageSnapshot.messagesRaw).not.toContain('audio_base64');

        runId = storageSnapshot.runId;
        sessionToken = storageSnapshot.token;

        await page.reload();
        await expect(page.locator('.assistant-bubble')).toHaveCount(3, { timeout: 15000 });
        await expect(page.locator('.feedback-item:not(.feedback-pending-item)')).toHaveCount(3);
      });

      const headers = bearerHeaders(sessionToken!);

      await test.step('Verify ADK DB persistence and idempotent Turn 2 replay', async () => {
        const messagesRes = await request.get(
          `${API_BASE_URL}/api/v1/sessions/${runId!}/messages`,
          {
            headers,
          },
        );
        expect(messagesRes.status()).toBe(200);
        const messagesBody = (await messagesRes.json()) as SessionMessagesResponse;
        expect(messagesBody.run_id).toBe(runId);
        expect(messagesBody.messages).toHaveLength(6);
        const inlineFeedback = messagesBody.inline_feedback ?? [];
        expect(inlineFeedback).toHaveLength(3);
        expect(inlineFeedback.every((item) => item.status === 'ready')).toBe(true);

        expect(turnRequests.length).toBeGreaterThanOrEqual(2);
        const replayRes = await request.post(`${API_BASE_URL}/api/v1/sessions/${runId!}/turn`, {
          headers,
          data: {
            turn_id: turnRequests[1].turn_id,
            teacher_text: "Sage, how is your equation different from Ash's?",
            include_audio: true,
          },
        });
        expect(replayRes.status()).toBe(200);
        const replayEvents = parseSseBody(await replayRes.text());
        expect(replayEvents.find((evt) => evt.event === 'done')?.data['replayed']).toBe(true);

        const afterReplay = (await (
          await request.get(`${API_BASE_URL}/api/v1/sessions/${runId!}/messages`, { headers })
        ).json()) as SessionMessagesResponse;
        expect(afterReplay.messages).toHaveLength(6);
      });

      await test.step('Generate server-side summary feedback via End button and delete session run', async () => {
        await page.getByRole('button', { name: /^end$/i }).click();
        const summaryDialog = page.getByRole('dialog');
        await expect(summaryDialog).toBeVisible({ timeout: 15000 });
        await expect(summaryDialog.getByText('Session Summary')).toBeVisible();
        await expect(summaryDialog).toContainText('Completed a 3-turn classroom discussion');
        await expect(summaryDialog.getByText('Key Moments')).toBeVisible();
        await expect(summaryDialog.getByText('Celebration')).toBeVisible();

        const deleteRes = await request.delete(`${API_BASE_URL}/api/v1/sessions/${runId!}`, {
          headers,
        });
        expect(deleteRes.status()).toBe(200);

        const afterDeleteRes = await request.get(`${API_BASE_URL}/api/v1/sessions/${runId!}`, {
          headers,
        });
        expect(afterDeleteRes.status()).toBe(404);
        runId = null;
      });
    } finally {
      if (sessionToken) {
        await deleteSimulationRunIfPresent(request, sessionToken, runId);
      }
    }
  });

  test('records a teacher voice turn through the classroom UI mic button', async ({
    page,
    request,
  }) => {
    await installMockVoiceRecorder(page);
    let runId: string | null = null;
    let sessionToken: string | null = null;

    try {
      await loginAndExpectLanding(
        page,
        E2E_ACCOUNTS.teacherAlpha.email,
        E2E_ACCOUNTS.teacherAlpha.password,
      );
      await startClassroomForScenario(page, 'Systems of Linear Equations');

      await page.getByRole('button', { name: /record voice message/i }).click();
      await expect(page.getByRole('button', { name: /stop recording/i })).toBeVisible();
      await page.getByRole('button', { name: /stop recording/i }).click();

      await expect(page.locator('.assistant-bubble')).toHaveCount(2, { timeout: 15000 });
      await expect(page.locator('.user-bubble').last()).toContainText(
        'Can you explain why different slopes give one solution?',
      );
      await expect(page.locator('.user-bubble .user-inline-audio-button').last()).toBeVisible();
      await expect(page.locator('.assistant-bubble .inline-audio-button').nth(1)).toBeVisible();

      const snapshot = await page.evaluate(() => ({
        runId: localStorage.getItem('chat_active_run_id'),
        token: localStorage.getItem('token'),
      }));
      runId = snapshot.runId;
      sessionToken = snapshot.token;

      const messagesRes = await request.get(`${API_BASE_URL}/api/v1/sessions/${runId!}/messages`, {
        headers: bearerHeaders(sessionToken!),
      });
      expect(messagesRes.status()).toBe(200);
      const body = (await messagesRes.json()) as SessionMessagesResponse;
      const messages = body.messages ?? [];
      expect(messages).toHaveLength(4);
      expect(messages.some((m) => m.text.includes('different slopes give one solution'))).toBe(
        true,
      );
    } finally {
      if (sessionToken) {
        await deleteSimulationRunIfPresent(request, sessionToken, runId);
      }
    }
  });

  test('degrades gracefully with UI warning banners when TTS or inline feedback fails', async ({
    page,
    request,
  }) => {
    let runId: string | null = null;
    let sessionToken: string | null = null;

    try {
      await loginAndExpectLanding(
        page,
        E2E_ACCOUNTS.teacherAlpha.email,
        E2E_ACCOUNTS.teacherAlpha.password,
      );
      await startClassroomForScenario(page, 'Systems of Linear Equations');

      const input = page.getByPlaceholder('Type your response or question to the students...');

      // Trigger non-fatal TTS failure -> student reply completes, warning banner shows
      await input.fill('Sage, test [E2E_FAIL_TTS] graceful audio degradation.');
      await page.getByRole('button', { name: /^submit$/i }).click();

      await expect(page.locator('.assistant-bubble')).toHaveCount(2, { timeout: 15000 });
      await expect(page.locator('.warning-message').first()).toBeVisible({ timeout: 15000 });
      await expect(page.locator('.assistant-bubble').nth(1)).toContainText('[E2E_FAIL_TTS]');

      // Trigger non-fatal inline feedback failure -> student reply completes, Postgres stores status='failed'
      await input.fill('Puck, test [E2E_FAIL_FEEDBACK] graceful coaching degradation.');
      await page.getByRole('button', { name: /^submit$/i }).click();

      await expect(page.locator('.assistant-bubble')).toHaveCount(3, { timeout: 15000 });
      await expect(page.locator('.warning-message')).toContainText([/inline feedback/i]);

      const snapshot = await page.evaluate(() => ({
        runId: localStorage.getItem('chat_active_run_id'),
        token: localStorage.getItem('token'),
      }));
      runId = snapshot.runId;
      sessionToken = snapshot.token;

      const messagesRes = await request.get(`${API_BASE_URL}/api/v1/sessions/${runId!}/messages`, {
        headers: bearerHeaders(sessionToken!),
      });
      expect(messagesRes.status()).toBe(200);
      const body = (await messagesRes.json()) as SessionMessagesResponse;
      expect((body.inline_feedback ?? []).some((item) => item.status === 'failed')).toBe(true);
    } finally {
      if (sessionToken) {
        await deleteSimulationRunIfPresent(request, sessionToken, runId);
      }
    }
  });

  test('preserves simulation session and summary feedback after deleting its parent scenario', async ({
    page,
    request,
  }) => {
    const suffix = uniqueSuffix();
    const scenarioName = `Snapshot Survival ${suffix}`;
    const alphaAuth = await apiLoginAndCreateSession(
      request,
      E2E_ACCOUNTS.teacherAlpha.email,
      E2E_ACCOUNTS.teacherAlpha.password,
    );
    const headers = bearerHeaders(alphaAuth.sessionToken);

    let scenarioId: number | null = null;
    let personalityId: number | null = null;
    let runId: string | null = null;

    try {
      const scenarioRes = await request.post(`${API_BASE_URL}/api/v1/user-content/scenarios`, {
        headers,
        data: {
          name: scenarioName,
          description: 'Temporary scenario to test snapshot preservation.',
          overview: 'Verify session survives scenario deletion.',
          system_instructions: 'Act as an 8th-grade math student.',
          initial_prompt: 'How do slopes determine intersection?',
          teaching_objectives: 'Justify slope comparisons.',
        },
      });
      expect(scenarioRes.status()).toBe(200);
      scenarioId = ((await scenarioRes.json()) as ScenarioAdminResponse).id;

      const persRes = await request.post(
        `${API_BASE_URL}/api/v1/user-content/agent-personalities`,
        {
          headers,
          data: {
            name: `Snapshot Pers ${suffix}`,
            personality_description: 'Curious and concise.',
          },
        },
      );
      expect(persRes.status()).toBe(200);
      personalityId = ((await persRes.json()) as AgentPersonalityResponse).id;

      const agentRes = await request.post(`${API_BASE_URL}/api/v1/user-content/agents`, {
        headers,
        data: {
          id: `snap_student_${suffix.replace(/[^a-z0-9]/gi, '_')}`,
          name: 'Nora',
          scenario_id: scenarioId,
          agent_personality_id: personalityId,
          voice: 'Aoede',
        },
      });
      expect(agentRes.status()).toBe(200);

      const fbRes = await request.post(`${API_BASE_URL}/api/v1/user-content/feedback`, {
        headers,
        data: {
          feedback_type: 'summary',
          scenario_id: scenarioId,
          objective: 'Summarize lesson',
          instructions: 'Provide structured reflection.',
          constraints: 'Be supportive.',
          context: 'Linear equations.',
        },
      });
      expect(fbRes.status()).toBe(200);

      const runRes = await request.post(`${API_BASE_URL}/api/v1/sessions`, {
        headers,
        data: { scenario_id: scenarioId, mode: 'classroom', orchestrator_backend: 'adk' },
      });
      expect(runRes.status()).toBe(201);
      runId = ((await runRes.json()) as SimulationSessionResponse).id;

      const turnRes = await request.post(`${API_BASE_URL}/api/v1/sessions/${runId}/turn`, {
        headers,
        data: {
          turn_id: `snap-t1-${suffix}`,
          teacher_text: 'Nora, why do two lines with different slopes intersect?',
          include_audio: false,
        },
      });
      expect(turnRes.status()).toBe(200);

      // Delete parent scenario through UI -> cascades child agent/feedback and detaches session
      await loginAndExpectLanding(
        page,
        E2E_ACCOUNTS.teacherAlpha.email,
        E2E_ACCOUNTS.teacherAlpha.password,
      );
      await page.goto('/app/my-content/scenarios');
      const row = page.locator('.scenarios-table tr').filter({ hasText: scenarioName });
      await expect(row).toBeVisible();
      await deleteRow(page, row, true);
      await expect(page.getByText('Scenario deleted successfully')).toBeVisible();
      scenarioId = null;

      // Simulation session still loads with scenario_id=null and generates summary from frozen snapshot
      const detachedRes = await request.get(`${API_BASE_URL}/api/v1/sessions/${runId}`, {
        headers,
      });
      expect(detachedRes.status()).toBe(200);
      const detached = (await detachedRes.json()) as SimulationSessionResponse;
      expect(detached.scenario_id).toBeNull();

      const summaryRes = await request.post(
        `${API_BASE_URL}/api/v1/sessions/${runId}/summary-feedback`,
        { headers },
      );
      expect(summaryRes.status()).toBe(200);
      const summaryBody = (await summaryRes.json()) as SessionSummaryFeedbackResponse;
      expect(typeof summaryBody.summary_feedback).toBe('object');
    } finally {
      await deleteSimulationRunIfPresent(request, alphaAuth.sessionToken, runId);
      if (scenarioId !== null) {
        await request.delete(`${API_BASE_URL}/api/v1/user-content/scenarios/${scenarioId}`, {
          headers,
        });
      }
      if (personalityId !== null) {
        await request.delete(
          `${API_BASE_URL}/api/v1/user-content/agent-personalities/${personalityId}`,
          { headers },
        );
      }
    }
  });

  test('isolates two concurrent teachers practicing different scenarios with zero cross-user state bleed', async ({
    browser,
    request,
  }) => {
    const alphaContext = await browser.newContext();
    const betaContext = await browser.newContext();
    const alphaPage = await alphaContext.newPage();
    const betaPage = await betaContext.newPage();

    let alphaState: { runId: string | null; token: string | null } = { runId: null, token: null };
    let betaState: { runId: string | null; token: string | null } = { runId: null, token: null };

    try {
      await Promise.all([
        loginAndExpectLanding(
          alphaPage,
          E2E_ACCOUNTS.teacherAlpha.email,
          E2E_ACCOUNTS.teacherAlpha.password,
        ),
        loginAndExpectLanding(
          betaPage,
          E2E_ACCOUNTS.teacherBeta.email,
          E2E_ACCOUNTS.teacherBeta.password,
        ),
      ]);

      await Promise.all([
        startClassroomForScenario(alphaPage, 'Systems of Linear Equations'),
        startClassroomForScenario(betaPage, 'Fish Tank'),
      ]);

      await alphaPage
        .getByPlaceholder('Type your response or question to the students...')
        .fill('Ash, why do opposite-reciprocal slopes intersect once?');
      await betaPage
        .getByPlaceholder('Type your response or question to the students...')
        .fill('Vex, how many fish belong in each tank?');

      await Promise.all([
        alphaPage.getByRole('button', { name: /^submit$/i }).click(),
        betaPage.getByRole('button', { name: /^submit$/i }).click(),
      ]);

      await Promise.all([
        expect(alphaPage.locator('.assistant-bubble')).toHaveCount(2, { timeout: 15000 }),
        expect(betaPage.locator('.assistant-bubble')).toHaveCount(2, { timeout: 15000 }),
      ]);

      await expect(alphaPage.locator('.student-name-label').nth(1)).toHaveText('Ash');
      await expect(betaPage.locator('.student-name-label').nth(1)).toHaveText('Vex');

      [alphaState, betaState] = await Promise.all([
        alphaPage.evaluate(() => ({
          runId: localStorage.getItem('chat_active_run_id'),
          token: localStorage.getItem('token'),
        })),
        betaPage.evaluate(() => ({
          runId: localStorage.getItem('chat_active_run_id'),
          token: localStorage.getItem('token'),
        })),
      ]);
      expect(alphaState.runId).toBeTruthy();
      expect(betaState.runId).toBeTruthy();
      expect(alphaState.runId).not.toBe(betaState.runId);

      const [alphaMsgsRes, betaMsgsRes] = await Promise.all([
        request.get(`${API_BASE_URL}/api/v1/sessions/${alphaState.runId!}/messages`, {
          headers: bearerHeaders(alphaState.token!),
        }),
        request.get(`${API_BASE_URL}/api/v1/sessions/${betaState.runId!}/messages`, {
          headers: bearerHeaders(betaState.token!),
        }),
      ]);
      const alphaList = ((await alphaMsgsRes.json()) as SessionMessagesResponse).messages ?? [];
      const betaList = ((await betaMsgsRes.json()) as SessionMessagesResponse).messages ?? [];

      expect(alphaList.some((m) => m.text.includes('opposite-reciprocal'))).toBe(true);
      expect(alphaList.some((m) => m.text.includes('fish belong'))).toBe(false);
      expect(betaList.some((m) => m.text.includes('fish belong'))).toBe(true);
      expect(betaList.some((m) => m.text.includes('opposite-reciprocal'))).toBe(false);
    } finally {
      if (alphaState.token) {
        await deleteSimulationRunIfPresent(request, alphaState.token, alphaState.runId);
      }
      if (betaState.token) {
        await deleteSimulationRunIfPresent(request, betaState.token, betaState.runId);
      }
      await alphaContext.close();
      await betaContext.close();
    }
  });
});
