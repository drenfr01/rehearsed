import { expect, test } from '@playwright/test';
import type {
  AgentPersonalityResponse,
  ScenarioAdminResponse,
  SimulationSessionResponse,
} from '../src/app/core/api';
import {
  API_BASE_URL,
  E2E_ACCOUNTS,
  apiLoginAndCreateSession,
  bearerHeaders,
  deleteRow,
  deleteSimulationRunIfPresent,
  expectAllForbidden,
  fillScenarioForm,
  loginAndExpectLanding,
  openRowEditDialog,
  selectMatOption,
  uniqueSuffix,
} from './fixtures/e2e-helpers';

test.describe('Full-Stack User-Content CRUD, Ownership & Cross-Tenant Isolation', () => {
  test('manages My Scenarios, Personalities, Agents, and Feedback CRUD plus global scenario copy', async ({
    page,
    request,
  }) => {
    const suffix = uniqueSuffix();
    const privateScenarioName = `Alpha Fractions ${suffix}`;
    const editedScenarioName = `Alpha Fractions Edited ${suffix}`;
    const privatePersonalityName = `Alpha Curious ${suffix}`;
    const privateAgentId = `alpha_agent_${suffix.replace(/[^a-z0-9]/gi, '_')}`;
    const feedbackObjective = `Press for visual models ${suffix}`;
    const editedFeedbackObjective = `Press for area models ${suffix}`;

    const alphaAuth = await apiLoginAndCreateSession(
      request,
      E2E_ACCOUNTS.teacherAlpha.email,
      E2E_ACCOUNTS.teacherAlpha.password,
    );
    const alphaHeaders = bearerHeaders(alphaAuth.sessionToken);

    let copiedScenarioId: number | null = null;
    let privateScenarioId: number | null = null;
    let privatePersonalityId: number | null = null;

    try {
      await loginAndExpectLanding(
        page,
        E2E_ACCOUNTS.teacherAlpha.email,
        E2E_ACCOUNTS.teacherAlpha.password,
      );

      await test.step('Copy global Fish Tank scenario to My Scenarios', async () => {
        const beforeScenarios = (await (
          await request.get(`${API_BASE_URL}/api/v1/user-content/scenarios`, {
            headers: alphaHeaders,
          })
        ).json()) as ScenarioAdminResponse[];
        const existingCopyIds = new Set(beforeScenarios.map((s) => s.id));

        const fishTankCard = page
          .locator('.scenario-card')
          .filter({ hasText: 'Fish Tank' })
          .first();
        await expect(fishTankCard).toBeVisible();
        await fishTankCard.getByRole('button', { name: /copy to my scenarios/i }).click();
        await expect(page.getByText('Copied "Fish Tank" to My Scenarios')).toBeVisible();

        const afterScenarios = (await (
          await request.get(`${API_BASE_URL}/api/v1/user-content/scenarios`, {
            headers: alphaHeaders,
          })
        ).json()) as ScenarioAdminResponse[];
        const createdCopy = afterScenarios.find(
          (s) => !existingCopyIds.has(s.id) && s.name.startsWith('Fish Tank (Copy)'),
        );
        expect(createdCopy).toBeTruthy();
        copiedScenarioId = createdCopy!.id;
      });

      await test.step('Create, edit, and verify Postgres persistence for a private scenario', async () => {
        await page.goto('/app/my-content/scenarios');
        await expect(
          page.locator('.scenarios-table tr').filter({ hasText: 'Fish Tank (Copy)' }).first(),
        ).toBeVisible();

        await page.getByRole('button', { name: /create new scenario/i }).click();
        const scenarioForm = page.locator('form.create-form');
        await fillScenarioForm(scenarioForm, {
          name: privateScenarioName,
          description: 'Private fraction equivalence practice.',
          overview: 'Grade 4 fractions discussion.',
          systemInstructions: 'Simulate Grade 4 math students.',
          initialPrompt: 'Why is 2/4 equivalent to 1/2?',
          teachingObjectives: 'Surface visual fraction models.',
        });
        await scenarioForm.getByRole('button', { name: /create scenario/i }).click();
        await expect(page.getByText('Scenario created successfully')).toBeVisible();

        const createdRow = page
          .locator('.scenarios-table tr')
          .filter({ hasText: privateScenarioName });
        await expect(createdRow).toBeVisible();

        const editDialog = await openRowEditDialog(page, createdRow);
        await editDialog.getByLabel('Name').fill(editedScenarioName);
        await editDialog.getByRole('button', { name: /save changes/i }).click();
        await expect(page.getByText('Scenario updated successfully')).toBeVisible();

        await page.reload();
        await expect(
          page.locator('.scenarios-table tr').filter({ hasText: editedScenarioName }),
        ).toBeVisible();

        const scenarios = (await (
          await request.get(`${API_BASE_URL}/api/v1/user-content/scenarios`, {
            headers: alphaHeaders,
          })
        ).json()) as ScenarioAdminResponse[];
        privateScenarioId = scenarios.find((s) => s.name === editedScenarioName)?.id ?? null;
        expect(privateScenarioId).not.toBeNull();
      });

      await test.step('Create local personality, local agent, and CRUD local feedback', async () => {
        await page.goto('/app/my-content/personalities');
        await page.getByRole('button', { name: /create new personality/i }).click();
        const persForm = page.locator('form.create-form');
        await persForm.getByLabel('Name').fill(privatePersonalityName);
        await persForm
          .getByLabel('Personality Description')
          .fill('Draws fraction bars to explain reasoning.');
        await persForm.getByRole('button', { name: /create personality/i }).click();
        await expect(page.getByText('Agent personality created successfully')).toBeVisible();

        const personalities = (await (
          await request.get(`${API_BASE_URL}/api/v1/user-content/agent-personalities`, {
            headers: alphaHeaders,
          })
        ).json()) as AgentPersonalityResponse[];
        privatePersonalityId =
          personalities.find((p) => p.name === privatePersonalityName)?.id ?? null;
        expect(privatePersonalityId).not.toBeNull();

        await page.goto('/app/my-content/agents');
        await page.getByRole('button', { name: /create new agent/i }).click();
        const agentForm = page.locator('form.create-form');
        await agentForm.getByLabel('Agent ID').fill(privateAgentId);
        await agentForm.getByLabel('Name').fill('Lina');
        await selectMatOption(page, agentForm, 'Scenario', editedScenarioName);
        await selectMatOption(page, agentForm, 'Personality', privatePersonalityName);
        await selectMatOption(page, agentForm, 'Voice', 'Aoede');
        await agentForm.getByRole('button', { name: /create agent/i }).click();
        await expect(page.getByText('Agent created successfully')).toBeVisible();

        // My Feedback create, edit, and delete
        await page.goto('/app/my-content/feedback');
        await page.getByRole('button', { name: /create new feedback/i }).click();
        const feedbackForm = page.locator('form.create-form');
        await selectMatOption(page, feedbackForm, 'Scenario', editedScenarioName);
        await feedbackForm.getByLabel('Objective').fill(feedbackObjective);
        await feedbackForm.getByLabel('Instructions').fill('Coach on visual fraction prompts.');
        await feedbackForm.getByLabel('Constraints').fill('Keep coaching concise.');
        await feedbackForm.getByLabel('Context').fill('Grade 4 fractions.');
        await feedbackForm.getByRole('button', { name: /create feedback/i }).click();
        await expect(page.getByText('Feedback created successfully')).toBeVisible();

        const feedbackRow = page.locator('.data-table tr').filter({ hasText: editedScenarioName });
        await expect(feedbackRow).toBeVisible();
        const fbEditDialog = await openRowEditDialog(page, feedbackRow);
        await fbEditDialog.getByLabel('Objective').fill(editedFeedbackObjective);
        await fbEditDialog.getByRole('button', { name: /save changes/i }).click();
        await expect(page.getByText('Feedback updated successfully')).toBeVisible();

        await deleteRow(page, feedbackRow, true);
        await expect(page.getByText('Feedback deleted successfully')).toBeVisible();
      });

      await test.step('Delete private scenario via UI (cascades child agent)', async () => {
        await page.goto('/app/my-content/scenarios');
        const editedRow = page
          .locator('.scenarios-table tr')
          .filter({ hasText: editedScenarioName });
        await deleteRow(page, editedRow, true);
        await expect(page.getByText('Scenario deleted successfully')).toBeVisible();
        await expect(editedRow).toHaveCount(0);
        privateScenarioId = null;
      });
    } finally {
      if (privateScenarioId !== null) {
        await request.delete(`${API_BASE_URL}/api/v1/user-content/scenarios/${privateScenarioId}`, {
          headers: alphaHeaders,
        });
      }
      if (copiedScenarioId !== null) {
        await request.delete(`${API_BASE_URL}/api/v1/user-content/scenarios/${copiedScenarioId}`, {
          headers: alphaHeaders,
        });
      }
      if (privatePersonalityId !== null) {
        await request.delete(
          `${API_BASE_URL}/api/v1/user-content/agent-personalities/${privatePersonalityId}`,
          { headers: alphaHeaders },
        );
      }
    }
  });

  test('enforces cross-tenant 403 isolation across private scenarios and simulation runs', async ({
    page,
    request,
  }) => {
    const suffix = uniqueSuffix();
    const privateScenarioName = `Alpha Isolated ${suffix}`;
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

    let privateScenarioId: number | null = null;
    let alphaRunId: string | null = null;

    try {
      const scenarioRes = await request.post(`${API_BASE_URL}/api/v1/user-content/scenarios`, {
        headers: alphaHeaders,
        data: {
          name: privateScenarioName,
          description: 'Alpha-only private scenario.',
          overview: 'Isolated math lesson.',
          system_instructions: 'Simulate math students.',
          initial_prompt: 'How do ratios scale?',
          teaching_objectives: 'Press for multiplicative reasoning.',
        },
      });
      expect(scenarioRes.status()).toBe(200);
      privateScenarioId = ((await scenarioRes.json()) as ScenarioAdminResponse).id;

      const runRes = await request.post(`${API_BASE_URL}/api/v1/sessions`, {
        headers: alphaHeaders,
        data: { scenario_id: privateScenarioId, mode: 'classroom', orchestrator_backend: 'adk' },
      });
      expect(runRes.status()).toBe(201);
      alphaRunId = ((await runRes.json()) as SimulationSessionResponse).id;

      // Teacher Beta cannot see Alpha's private scenario anywhere in UI
      await loginAndExpectLanding(
        page,
        E2E_ACCOUNTS.teacherBeta.email,
        E2E_ACCOUNTS.teacherBeta.password,
      );
      await expect(page.getByText('Fish Tank', { exact: true })).toBeVisible();
      await expect(page.getByText(privateScenarioName)).toHaveCount(0);

      await page.goto('/app/my-content/scenarios');
      await expect(page.getByText(privateScenarioName)).toHaveCount(0);

      // Cross-tenant API matrix: Beta gets 403 across all private scenario and simulation run routes
      await expectAllForbidden(request, betaAuth.sessionToken, [
        { method: 'get', path: `/api/v1/scenario/get-by-id/${privateScenarioId}` },
        {
          method: 'put',
          path: `/api/v1/user-content/scenarios/${privateScenarioId}`,
          data: { name: 'Hijacked Name' },
        },
        { method: 'delete', path: `/api/v1/user-content/scenarios/${privateScenarioId}` },
        { method: 'post', path: `/api/v1/user-content/scenarios/${privateScenarioId}/copy` },
        { method: 'post', path: '/api/v1/sessions', data: { scenario_id: privateScenarioId } },
        { method: 'get', path: `/api/v1/sessions/${alphaRunId}` },
        { method: 'get', path: `/api/v1/sessions/${alphaRunId}/messages` },
        {
          method: 'post',
          path: `/api/v1/sessions/${alphaRunId}/turn`,
          data: { turn_id: 'beta-hijack', teacher_text: 'Hello?' },
        },
        { method: 'post', path: `/api/v1/sessions/${alphaRunId}/summary-feedback` },
        { method: 'delete', path: `/api/v1/sessions/${alphaRunId}` },
      ]);
    } finally {
      await deleteSimulationRunIfPresent(request, alphaAuth.sessionToken, alphaRunId);
      if (privateScenarioId !== null) {
        await request.delete(`${API_BASE_URL}/api/v1/user-content/scenarios/${privateScenarioId}`, {
          headers: alphaHeaders,
        });
      }
    }
  });
});
