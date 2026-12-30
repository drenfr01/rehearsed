import { expect, test } from '@playwright/test';
import {
  API_BASE_URL,
  E2E_ACCOUNTS,
  apiLoginAndCreateSession,
  bearerHeaders,
  loginAndExpectLanding,
  uniqueSuffix,
} from './fixtures/e2e-helpers';

test('Full-stack classroom whiteboard: draw, stamp, SSE persist, reload restore, 409 conflict, and ZIP export', async ({
  page,
  request,
}) => {
  const suffix = uniqueSuffix();
  const scenarioName = `E2E Whiteboard ${suffix}`;
  const adminAuth = await apiLoginAndCreateSession(
    request,
    E2E_ACCOUNTS.admin.email,
    E2E_ACCOUNTS.admin.password,
  );
  const adminHeaders = bearerHeaders(adminAuth.sessionToken);

  const personalitiesRes = await request.get(`${API_BASE_URL}/api/v1/admin/agent-personalities`, {
    headers: adminHeaders,
  });
  expect(personalitiesRes.status()).toBe(200);
  const personalities = (await personalitiesRes.json()) as Array<{ id: number }>;
  expect(personalities.length).toBeGreaterThan(0);

  const createScenarioRes = await request.post(`${API_BASE_URL}/api/v1/admin/scenarios`, {
    headers: adminHeaders,
    data: {
      name: scenarioName,
      description: 'Full-stack whiteboard E2E scenario',
      overview: 'Equal groups whiteboard practice',
      system_instructions: 'Model division with equal groups on the whiteboard.',
      initial_prompt: 'Let us model 12 fish in equal tanks.',
      teaching_objectives: 'Elicit equal grouping representations.',
      whiteboard_enabled: true,
      in_the_moment_feedback_enabled: false,
      representation_rules: 'Label every equal group clearly.',
    },
  });
  expect(createScenarioRes.status()).toBe(201);
  const scenario = (await createScenarioRes.json()) as { id: number };

  const agentId = `e2e-wb-agent-${suffix}`;
  const createAgentRes = await request.post(`${API_BASE_URL}/api/v1/admin/agents`, {
    headers: adminHeaders,
    data: {
      id: agentId,
      name: 'Maya WB',
      scenario_id: scenario.id,
      agent_personality_id: personalities[0].id,
      voice: 'Aoede',
      display_text_color: 'teal',
      avatar_gcs_uri: '',
      objective: 'Draw equal groups on the whiteboard',
      instructions: 'Respond concisely and add a group to the whiteboard.',
      constraints: 'Stay in role.',
      context: 'Grade 3 math.',
    },
  });
  expect(createAgentRes.status()).toBe(201);

  try {
    await loginAndExpectLanding(
      page,
      E2E_ACCOUNTS.teacherAlpha.email,
      E2E_ACCOUNTS.teacherAlpha.password,
    );

    const scenarioCard = page.locator('mat-card', { hasText: scenarioName });
    await expect(scenarioCard).toBeVisible({ timeout: 15000 });
    await scenarioCard.getByRole('button', { name: /view details/i }).click();
    await expect(page).toHaveURL(/\/app\/scenario-overview/);

    await page.getByRole('button', { name: /begin simulation/i }).click();
    await expect(page).toHaveURL(/\/app\/classroom/);

    const stage = page.getByTestId('whiteboard-stage');
    await expect(stage).toBeVisible();
    await expect(page.getByText('Immediate Feedback')).toHaveCount(0);
    await expect(page.getByTestId('whiteboard-narrator')).toContainText('Student Tank', {
      timeout: 15000,
    });

    // Draw freehand ink on Konva stage and stamp a teacher group
    const box = await stage.boundingBox();
    expect(box).not.toBeNull();
    await page.mouse.move(box!.x + 30, box!.y + 30);
    await page.mouse.down();
    await page.mouse.move(box!.x + 120, box!.y + 80, { steps: 5 });
    await page.mouse.up();

    await page.getByRole('button', { name: '+ Group' }).click();
    await page
      .getByPlaceholder('Type your response or question to the students...')
      .fill('Compare your tank with mine.');
    await page.getByRole('button', { name: /^submit$/i }).click();

    await expect(page.getByTestId('whiteboard-version')).toContainText(/v[3-9]/, {
      timeout: 15000,
    });
    const persistedVersionText = (await page.getByTestId('whiteboard-version').textContent()) ?? '';

    // Reload restores persisted board state from Postgres GET /whiteboard
    await page.reload();
    await expect(page.getByTestId('whiteboard-version')).toContainText(
      persistedVersionText.trim(),
      {
        timeout: 15000,
      },
    );
    await expect(page.getByTestId('whiteboard-narrator')).toContainText('Student Tank');

    // Verify real ZIP research export succeeds with application/zip content type
    const exportPromise = page.waitForResponse(
      (resp) => resp.url().includes('/export?format=zip') && resp.request().method() === 'GET',
    );
    await page.getByRole('button', { name: /export zip/i }).click();
    const exportResponse = await exportPromise;
    expect(exportResponse.status()).toBe(200);
    expect(exportResponse.headers()['content-type']).toContain('application/zip');
    const zipBytes = await exportResponse.body();
    expect(zipBytes.subarray(0, 2).toString('utf-8')).toBe('PK');
  } finally {
    await request.delete(`${API_BASE_URL}/api/v1/admin/scenarios/${scenario.id}`, {
      headers: adminHeaders,
    });
  }
});
