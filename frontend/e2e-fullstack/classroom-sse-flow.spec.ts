import { expect, test } from '@playwright/test';
import type { SessionMessagesResponse } from '../src/app/core/api';
import {
  API_BASE_URL,
  E2E_ACCOUNTS,
  loginAndExpectLanding,
  parseSseBody,
} from './fixtures/e2e-helpers';

test.describe('Full-Stack Multi-Turn Classroom SSE, ADK Persistence & Summary Feedback', () => {
  test('executes live multi-turn SSE classroom rehearsal, verifies ADK DB persistence, idempotent replay, voice ingress, and server-side summary feedback', async ({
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

    await loginAndExpectLanding(
      page,
      E2E_ACCOUNTS.teacherAlpha.email,
      E2E_ACCOUNTS.teacherAlpha.password,
    );

    // 1. Select real seeded "Systems of Linear Equations" scenario and inspect overview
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

    // 2. Begin simulation -> live POST /api/v1/sessions + Turn 1 SSE (initial prompt)
    await page.getByRole('button', { name: /begin simulation/i }).click();
    await expect(page).toHaveURL(/\/app\/classroom/);

    await expect(page.locator('.assistant-bubble')).toHaveCount(1, { timeout: 15000 });
    await expect(page.locator('.assistant-bubble').first()).toContainText('different slopes');
    await expect(page.locator('.feedback-item:not(.feedback-pending-item)')).toHaveCount(1, {
      timeout: 15000,
    });
    // Streaming 24 kHz PCM chunks committed -> inline audio playback button visible
    await expect(page.locator('.assistant-bubble .inline-audio-button').first()).toBeVisible();

    // 3. Turn 2: direct vocative fast-path to Sage
    const input = page.getByPlaceholder('Type your response or question to the students...');
    await input.fill("Sage, how is your equation different from Ash's?");
    await page.getByRole('button', { name: /^submit$/i }).click();

    await expect(page.locator('.assistant-bubble')).toHaveCount(2, { timeout: 15000 });
    await expect(page.locator('.student-name-label').nth(1)).toHaveText('Sage');
    await expect(page.locator('.assistant-bubble').nth(1)).toContainText("different from Ash's");
    await expect(page.locator('.feedback-item:not(.feedback-pending-item)')).toHaveCount(2, {
      timeout: 15000,
    });

    // 4. Turn 3: direct vocative fast-path to Puck
    await input.fill('Puck, do both lines need the same y-intercept?');
    await page.getByRole('button', { name: /^submit$/i }).click();

    await expect(page.locator('.assistant-bubble')).toHaveCount(3, { timeout: 15000 });
    await expect(page.locator('.student-name-label').nth(2)).toHaveText('Puck');
    await expect(page.locator('.assistant-bubble').nth(2)).toContainText('same y-intercept');
    await expect(page.locator('.feedback-item:not(.feedback-pending-item)')).toHaveCount(3, {
      timeout: 15000,
    });

    // 5. Verify localStorage never stores raw base64 audio blobs (quota regression guard)
    const storageSnapshot = await page.evaluate(() => ({
      runId: localStorage.getItem('chat_active_run_id'),
      token: localStorage.getItem('token'),
      messagesRaw: localStorage.getItem('chat_graph_messages'),
    }));
    expect(storageSnapshot.runId).toBeTruthy();
    expect(storageSnapshot.token).toBeTruthy();
    expect(storageSnapshot.messagesRaw).toBeTruthy();
    expect(storageSnapshot.messagesRaw).not.toContain('audio_base64');

    const runId = storageSnapshot.runId!;
    const authHeaders = { Authorization: `Bearer ${storageSnapshot.token!}` };

    // 6. Verify real Postgres ADK events & public.inline_feedback via GET /sessions/{run_id}/messages
    const messagesRes = await request.get(`${API_BASE_URL}/api/v1/sessions/${runId}/messages`, {
      headers: authHeaders,
    });
    expect(messagesRes.status()).toBe(200);
    const messagesBody = (await messagesRes.json()) as SessionMessagesResponse;
    expect(messagesBody.run_id).toBe(runId);
    expect(messagesBody.messages).toHaveLength(6); // 3 teacher turns + 3 student replies
    const inlineFeedback = messagesBody.inline_feedback ?? [];
    expect(inlineFeedback).toHaveLength(3);
    expect(inlineFeedback.every((item) => item.status === 'ready')).toBe(true);

    // 7. Verify idempotent replay of Turn 2 does NOT duplicate ADK events
    expect(turnRequests.length).toBeGreaterThanOrEqual(2);
    const turn2Id = turnRequests[1].turn_id;
    const replayRes = await request.post(`${API_BASE_URL}/api/v1/sessions/${runId}/turn`, {
      headers: authHeaders,
      data: {
        turn_id: turn2Id,
        teacher_text: "Sage, how is your equation different from Ash's?",
        include_audio: true,
      },
    });
    expect(replayRes.status()).toBe(200);
    const replayEvents = parseSseBody(await replayRes.text());
    const replayDone = replayEvents.find((evt) => evt.event === 'done');
    expect(replayDone?.data['replayed']).toBe(true);

    const afterReplayMessages = (await (
      await request.get(`${API_BASE_URL}/api/v1/sessions/${runId}/messages`, {
        headers: authHeaders,
      })
    ).json()) as SessionMessagesResponse;
    expect(afterReplayMessages.messages).toHaveLength(6);

    // 8. Verify live single-call voice ingress SSE turn contract
    const fakeWebmBase64 = Buffer.from('fake-webm-audio-payload').toString('base64');
    const voiceTurnRes = await request.post(`${API_BASE_URL}/api/v1/sessions/${runId}/turn`, {
      headers: authHeaders,
      data: {
        turn_id: 'e2e-voice-turn-4',
        audio_base64: fakeWebmBase64,
        audio_mime_type: 'audio/webm',
        include_audio: true,
      },
    });
    expect(voiceTurnRes.status()).toBe(200);
    const voiceEvents = parseSseBody(await voiceTurnRes.text());
    const voiceEventNames = voiceEvents.map((e) => e.event);
    expect(voiceEventNames).toContain('utterance_transcribed');
    expect(voiceEventNames).toContain('student_text_delta');
    expect(voiceEventNames).toContain('student_response');
    expect(voiceEventNames).toContain('student_audio_chunk');
    expect(voiceEventNames).toContain('inline_feedback');
    expect(voiceEventNames.at(-1)).toBe('done');

    // 9. Click End button -> live server-side summary feedback reads Postgres ADK events & opens dialog
    await page.getByRole('button', { name: /^end$/i }).click();
    const summaryDialog = page.getByRole('dialog');
    await expect(summaryDialog).toBeVisible({ timeout: 15000 });
    await expect(summaryDialog.getByText('Session Summary')).toBeVisible();
    await expect(summaryDialog.getByText('Lesson Summary')).toBeVisible();
    // 4 teacher turns persisted in ADK DB (3 text + 1 voice turn)
    await expect(summaryDialog).toContainText('Completed a 4-turn classroom discussion');
    await expect(summaryDialog.getByText('Key Moments')).toBeVisible();
    await expect(summaryDialog.getByText('Celebration')).toBeVisible();
  });

  test('isolates two concurrent teachers practicing different scenarios with zero cross-user state bleed', async ({
    browser,
    request,
  }) => {
    const alphaContext = await browser.newContext();
    const betaContext = await browser.newContext();
    const alphaPage = await alphaContext.newPage();
    const betaPage = await betaContext.newPage();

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

      // Teacher Alpha opens Systems of Linear Equations; Teacher Beta opens Fish Tank
      await alphaPage
        .locator('.scenario-card')
        .filter({ hasText: 'Systems of Linear Equations' })
        .first()
        .getByRole('button', { name: /view details/i })
        .click();
      await betaPage
        .locator('.scenario-card')
        .filter({ hasText: 'Fish Tank' })
        .first()
        .getByRole('button', { name: /view details/i })
        .click();

      await Promise.all([
        alphaPage.getByRole('button', { name: /begin simulation/i }).click(),
        betaPage.getByRole('button', { name: /begin simulation/i }).click(),
      ]);

      await Promise.all([
        expect(alphaPage.locator('.assistant-bubble')).toHaveCount(1, { timeout: 15000 }),
        expect(betaPage.locator('.assistant-bubble')).toHaveCount(1, { timeout: 15000 }),
      ]);

      // Submit distinct teacher questions concurrently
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

      // Verify each teacher got their own scenario's student and zero cross-bleed in UI or DB
      await expect(alphaPage.locator('.student-name-label').nth(1)).toHaveText('Ash');
      await expect(betaPage.locator('.student-name-label').nth(1)).toHaveText('Vex');

      const [alphaState, betaState] = await Promise.all([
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
          headers: { Authorization: `Bearer ${alphaState.token!}` },
        }),
        request.get(`${API_BASE_URL}/api/v1/sessions/${betaState.runId!}/messages`, {
          headers: { Authorization: `Bearer ${betaState.token!}` },
        }),
      ]);
      const alphaMsgs = (await alphaMsgsRes.json()) as SessionMessagesResponse;
      const betaMsgs = (await betaMsgsRes.json()) as SessionMessagesResponse;

      const alphaList = alphaMsgs.messages ?? [];
      const betaList = betaMsgs.messages ?? [];
      expect(alphaList.some((m) => m.text.includes('opposite-reciprocal'))).toBe(true);
      expect(alphaList.some((m) => m.text.includes('fish belong'))).toBe(false);
      expect(betaList.some((m) => m.text.includes('fish belong'))).toBe(true);
      expect(betaList.some((m) => m.text.includes('opposite-reciprocal'))).toBe(false);
    } finally {
      await alphaContext.close();
      await betaContext.close();
    }
  });
});
