import { expect, test } from '@playwright/test';
import type { ScenarioAdminResponse, SimulationSessionResponse } from '../src/app/core/api';
import {
  API_BASE_URL,
  E2E_ACCOUNTS,
  apiLoginAndCreateSession,
  deleteRow,
  loginAndExpectLanding,
  openRowEditDialog,
  selectMatOption,
  uniqueSuffix,
} from './fixtures/e2e-helpers';

test.describe('Full-Stack User-Content Ownership & Cross-Tenant Isolation', () => {
  test('isolates private scenarios, user-content CRUD, and simulation runs across teachers', async ({
    browser,
    request,
  }) => {
    const suffix = uniqueSuffix();
    const privateScenarioName = `Alpha Fractions ${suffix}`;
    const editedScenarioName = `Alpha Fractions Edited ${suffix}`;
    const privatePersonalityName = `Alpha Curious ${suffix}`;
    const privateAgentId = `alpha_agent_${suffix.replace(/[^a-z0-9]/gi, '_')}`;

    const alphaContext = await browser.newContext();
    const betaContext = await browser.newContext();
    const alphaPage = await alphaContext.newPage();
    const betaPage = await betaContext.newPage();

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

    let copiedScenarioId: number | null = null;
    let privateScenarioId: number | null = null;

    try {
      // 1. Teacher Alpha logs in and copies global "Fish Tank" to My Scenarios via UI
      await loginAndExpectLanding(
        alphaPage,
        E2E_ACCOUNTS.teacherAlpha.email,
        E2E_ACCOUNTS.teacherAlpha.password,
      );
      const fishTankCard = alphaPage
        .locator('.scenario-card')
        .filter({ hasText: 'Fish Tank' })
        .first();
      await expect(fishTankCard).toBeVisible();
      await fishTankCard.getByRole('button', { name: /copy to my scenarios/i }).click();
      await expect(alphaPage.getByText('Copied "Fish Tank" to My Scenarios')).toBeVisible();

      // 2. Teacher Alpha creates and edits a private scenario in /app/my-content/scenarios
      await alphaPage.goto('/app/my-content/scenarios');
      await expect(
        alphaPage.locator('.scenarios-table tr').filter({ hasText: 'Fish Tank (Copy)' }),
      ).toBeVisible();

      await alphaPage.getByRole('button', { name: /create new scenario/i }).click();
      const scenarioForm = alphaPage.locator('form.create-form');
      await scenarioForm.getByLabel('Name').fill(privateScenarioName);
      await scenarioForm.getByLabel('Description').fill('Private fraction equivalence practice.');
      await scenarioForm.getByLabel('Overview').fill('Grade 4 fractions discussion.');
      await scenarioForm.getByLabel('System Instructions').fill('Simulate Grade 4 math students.');
      await scenarioForm.getByLabel('Initial Prompt').fill('Why is 2/4 equivalent to 1/2?');
      await scenarioForm.getByLabel('Teaching Objectives').fill('Surface visual fraction models.');
      await scenarioForm.getByRole('button', { name: /create scenario/i }).click();
      await expect(alphaPage.getByText('Scenario created successfully')).toBeVisible();

      const createdRow = alphaPage
        .locator('.scenarios-table tr')
        .filter({ hasText: privateScenarioName });
      await expect(createdRow).toBeVisible();

      const editDialog = await openRowEditDialog(alphaPage, createdRow);
      await editDialog.getByLabel('Name').fill(editedScenarioName);
      await editDialog.getByRole('button', { name: /save changes/i }).click();
      await expect(alphaPage.getByText('Scenario updated successfully')).toBeVisible();

      // Reload and confirm Postgres persistence
      await alphaPage.reload();
      await expect(
        alphaPage.locator('.scenarios-table tr').filter({ hasText: editedScenarioName }),
      ).toBeVisible();

      // 3. Teacher Alpha creates a local personality & local student agent tied to the private scenario
      await alphaPage.goto('/app/my-content/personalities');
      await alphaPage.getByRole('button', { name: /create new personality/i }).click();
      const persForm = alphaPage.locator('form.create-form');
      await persForm.getByLabel('Name').fill(privatePersonalityName);
      await persForm
        .getByLabel('Personality Description')
        .fill('Draws fraction bars to explain reasoning.');
      await persForm.getByRole('button', { name: /create personality/i }).click();
      await expect(alphaPage.getByText('Agent personality created successfully')).toBeVisible();

      await alphaPage.goto('/app/my-content/agents');
      await alphaPage.getByRole('button', { name: /create new agent/i }).click();
      const agentForm = alphaPage.locator('form.create-form');
      await agentForm.getByLabel('Agent ID').fill(privateAgentId);
      await agentForm.getByLabel('Name').fill('Lina');
      await selectMatOption(alphaPage, agentForm, 'Scenario', editedScenarioName);
      await selectMatOption(alphaPage, agentForm, 'Personality', privatePersonalityName);
      await selectMatOption(alphaPage, agentForm, 'Voice', 'Aoede');
      await agentForm.getByRole('button', { name: /create agent/i }).click();
      await expect(alphaPage.getByText('Agent created successfully')).toBeVisible();

      // Resolve created scenario IDs from live API
      const alphaScenariosRes = await request.get(`${API_BASE_URL}/api/v1/user-content/scenarios`, {
        headers: { Authorization: `Bearer ${alphaAuth.sessionToken}` },
      });
      expect(alphaScenariosRes.status()).toBe(200);
      const alphaScenarios = (await alphaScenariosRes.json()) as ScenarioAdminResponse[];
      const privateScenario = alphaScenarios.find((s) => s.name === editedScenarioName);
      const copiedScenario = alphaScenarios.find((s) => s.name.startsWith('Fish Tank (Copy)'));
      expect(privateScenario).toBeTruthy();
      expect(copiedScenario).toBeTruthy();
      privateScenarioId = privateScenario!.id;
      copiedScenarioId = copiedScenario!.id;

      // 4. Teacher Beta logs in -> cannot see Alpha's private or copied scenarios in UI
      await loginAndExpectLanding(
        betaPage,
        E2E_ACCOUNTS.teacherBeta.email,
        E2E_ACCOUNTS.teacherBeta.password,
      );
      await expect(betaPage.getByText('Fish Tank', { exact: true })).toBeVisible();
      await expect(betaPage.getByText(editedScenarioName)).toHaveCount(0);
      await expect(betaPage.getByText('Fish Tank (Copy)')).toHaveCount(0);

      await betaPage.goto('/app/my-content/scenarios');
      await expect(betaPage.getByText(editedScenarioName)).toHaveCount(0);

      // 5. Cross-tenant API matrix: Teacher Beta receives 403 on ALL of Alpha's private scenario endpoints
      const betaHeaders = { Authorization: `Bearer ${betaAuth.sessionToken}` };
      expect(
        (
          await request.get(`${API_BASE_URL}/api/v1/scenario/get-by-id/${privateScenarioId}`, {
            headers: betaHeaders,
          })
        ).status(),
      ).toBe(403);
      expect(
        (
          await request.put(`${API_BASE_URL}/api/v1/user-content/scenarios/${privateScenarioId}`, {
            headers: betaHeaders,
            data: { name: 'Hijacked Name' },
          })
        ).status(),
      ).toBe(403);
      expect(
        (
          await request.delete(
            `${API_BASE_URL}/api/v1/user-content/scenarios/${privateScenarioId}`,
            { headers: betaHeaders },
          )
        ).status(),
      ).toBe(403);
      expect(
        (
          await request.post(
            `${API_BASE_URL}/api/v1/user-content/scenarios/${privateScenarioId}/copy`,
            { headers: betaHeaders },
          )
        ).status(),
      ).toBe(403);
      expect(
        (
          await request.post(`${API_BASE_URL}/api/v1/sessions`, {
            headers: betaHeaders,
            data: { scenario_id: privateScenarioId },
          })
        ).status(),
      ).toBe(403);

      // 6. Teacher Alpha creates a simulation session on their private scenario; Teacher Beta gets 403 across all run endpoints
      const alphaRunRes = await request.post(`${API_BASE_URL}/api/v1/sessions`, {
        headers: { Authorization: `Bearer ${alphaAuth.sessionToken}` },
        data: { scenario_id: privateScenarioId, mode: 'classroom', orchestrator_backend: 'adk' },
      });
      expect(alphaRunRes.status()).toBe(201);
      const alphaRun = (await alphaRunRes.json()) as SimulationSessionResponse;

      expect(
        (
          await request.get(`${API_BASE_URL}/api/v1/sessions/${alphaRun.id}`, {
            headers: betaHeaders,
          })
        ).status(),
      ).toBe(403);
      expect(
        (
          await request.get(`${API_BASE_URL}/api/v1/sessions/${alphaRun.id}/messages`, {
            headers: betaHeaders,
          })
        ).status(),
      ).toBe(403);
      expect(
        (
          await request.post(`${API_BASE_URL}/api/v1/sessions/${alphaRun.id}/turn`, {
            headers: betaHeaders,
            data: { turn_id: 'beta-hijack', teacher_text: 'Hello?' },
          })
        ).status(),
      ).toBe(403);
      expect(
        (
          await request.post(`${API_BASE_URL}/api/v1/sessions/${alphaRun.id}/summary-feedback`, {
            headers: betaHeaders,
          })
        ).status(),
      ).toBe(403);
      expect(
        (
          await request.delete(`${API_BASE_URL}/api/v1/sessions/${alphaRun.id}`, {
            headers: betaHeaders,
          })
        ).status(),
      ).toBe(403);

      // 7. Teacher Alpha deletes the private scenario cleanly via UI
      await alphaPage.goto('/app/my-content/scenarios');
      const editedRow = alphaPage
        .locator('.scenarios-table tr')
        .filter({ hasText: editedScenarioName });
      await deleteRow(alphaPage, editedRow, true);
      await expect(alphaPage.getByText('Scenario deleted successfully')).toBeVisible();
      await expect(editedRow).toHaveCount(0);
      privateScenarioId = null;
    } finally {
      const alphaHeaders = { Authorization: `Bearer ${alphaAuth.sessionToken}` };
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
      await alphaContext.close();
      await betaContext.close();
    }
  });
});
