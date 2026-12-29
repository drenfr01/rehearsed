import { expect, type Page, test } from '@playwright/test';
import type {
  AgentLlmConfigResponse,
  LlmModelResponse,
  ScenarioWithOwnerResponse,
  SimulationSessionResponse,
} from '../src/app/core/api';
import {
  API_BASE_URL,
  E2E_ACCOUNTS,
  apiLoginAndCreateSession,
  deleteRow,
  loginAndExpectLanding,
  selectMatOption,
  uniqueSuffix,
} from './fixtures/e2e-helpers';

function configCard(page: Page, title: string) {
  return page.locator('.config-card').filter({
    has: page.locator('.config-title', { hasText: new RegExp(`^${title}$`) }),
  });
}

test.describe('Full-Stack Admin LLM Config -> simulation_session.resolved_llm_config Snapshots', () => {
  test('persists Admin LLM config changes, enforces 422 validation, freezes snapshots, and reflects live global edits', async ({
    browser,
    request,
  }) => {
    const adminAuth = await apiLoginAndCreateSession(
      request,
      E2E_ACCOUNTS.admin.email,
      E2E_ACCOUNTS.admin.password,
    );
    const teacherAuth = await apiLoginAndCreateSession(
      request,
      E2E_ACCOUNTS.teacherAlpha.email,
      E2E_ACCOUNTS.teacherAlpha.password,
    );

    const modelsRes = await request.get(`${API_BASE_URL}/api/v1/llm-models`, {
      headers: { Authorization: `Bearer ${adminAuth.sessionToken}` },
    });
    expect(modelsRes.status()).toBe(200);
    const models = (await modelsRes.json()) as LlmModelResponse[];
    const heliumModel = models.find((m) => m.name === 'gemini-helium');
    const neonModel = models.find((m) => m.name === 'gemini-4-neon');
    expect(heliumModel).toBeTruthy();
    expect(neonModel).toBeTruthy();

    const initialConfigsRes = await request.get(`${API_BASE_URL}/api/v1/llm-config`, {
      headers: { Authorization: `Bearer ${adminAuth.sessionToken}` },
    });
    expect(initialConfigsRes.status()).toBe(200);
    const initialConfigs = (await initialConfigsRes.json()) as AgentLlmConfigResponse[];

    const adminContext = await browser.newContext();
    const adminPage = await adminContext.newPage();

    try {
      await loginAndExpectLanding(adminPage, E2E_ACCOUNTS.admin.email, E2E_ACCOUNTS.admin.password);
      await adminPage.goto('/app/admin/app-config');

      for (const label of [
        'Student Agent',
        'Student Choice Agent',
        'Voice Ingress',
        'Inline Feedback',
        'Summary Feedback',
      ]) {
        await expect(configCard(adminPage, label)).toBeVisible({ timeout: 10000 });
      }

      // 1. Switch Student Agent -> gemini-4-neon (medium) and Voice Ingress -> gemini-4-neon (clamped to low)
      const studentCard = configCard(adminPage, 'Student Agent');
      await selectMatOption(adminPage, studentCard, 'Select model', 'gemini-4-neon');
      await expect(adminPage.getByText(/Student Agent updated to gemini-4-neon/)).toBeVisible();

      await selectMatOption(adminPage, studentCard, 'Select thinking level', 'medium');
      await expect(
        adminPage.getByText('Student Agent updated to gemini-4-neon (medium)'),
      ).toBeVisible();

      const voiceCard = configCard(adminPage, 'Voice Ingress');
      await selectMatOption(adminPage, voiceCard, 'Select model', 'gemini-4-neon');
      await expect(
        adminPage.getByText('Voice Ingress updated to gemini-4-neon (low)'),
      ).toBeVisible();

      // 2. Reload page and verify Postgres persistence
      await adminPage.reload();
      await expect(
        configCard(adminPage, 'Student Agent').getByRole('combobox', { name: 'Select model' }),
      ).toContainText('gemini-4-neon');
      await expect(
        configCard(adminPage, 'Student Agent').getByRole('combobox', {
          name: 'Select thinking level',
        }),
      ).toContainText('medium');
      await expect(
        configCard(adminPage, 'Voice Ingress').getByRole('combobox', {
          name: 'Select thinking level',
        }),
      ).toContainText('low');

      // 3. Real FastAPI backend rejects invalid (gemini-4-neon, minimal) pair with 422
      const invalidConfigRes = await request.post(`${API_BASE_URL}/api/v1/llm-config`, {
        headers: { Authorization: `Bearer ${adminAuth.sessionToken}` },
        data: {
          agent_type: 'voice_ingress',
          llm_model_id: neonModel!.id,
          thinking_level: 'minimal',
        },
      });
      expect(invalidConfigRes.status()).toBe(422);

      // 4. Teacher starts a simulation session -> verify resolved_llm_config snapshot in Postgres
      const scenariosRes = await request.get(`${API_BASE_URL}/api/v1/scenario/get-all`, {
        headers: { Authorization: `Bearer ${teacherAuth.sessionToken}` },
      });
      expect(scenariosRes.status()).toBe(200);
      const scenarios = (await scenariosRes.json()) as ScenarioWithOwnerResponse[];
      const linearSystems = scenarios.find((s) => s.name === 'Systems of Linear Equations');
      expect(linearSystems).toBeTruthy();

      const run1CreateRes = await request.post(`${API_BASE_URL}/api/v1/sessions`, {
        headers: { Authorization: `Bearer ${teacherAuth.sessionToken}` },
        data: { scenario_id: linearSystems!.id, mode: 'classroom', orchestrator_backend: 'adk' },
      });
      expect(run1CreateRes.status()).toBe(201);
      const run1 = (await run1CreateRes.json()) as SimulationSessionResponse;

      expect(run1.resolved_llm_config?.['student_agent']).toMatchObject({
        model_name: 'gemini-4-neon',
        thinking_level: 'medium',
      });
      expect(run1.resolved_llm_config?.['voice_ingress']).toMatchObject({
        model_name: 'gemini-4-neon',
        thinking_level: 'low',
      });

      // 5. Admin updates Student Agent back to gemini-helium (low) via UI
      await selectMatOption(
        adminPage,
        configCard(adminPage, 'Student Agent'),
        'Select model',
        'gemini-helium',
      );
      await expect(adminPage.getByText(/Student Agent updated to gemini-helium/)).toBeVisible();
      await selectMatOption(
        adminPage,
        configCard(adminPage, 'Student Agent'),
        'Select thinking level',
        'low',
      );
      await expect(
        adminPage.getByText('Student Agent updated to gemini-helium (low)'),
      ).toBeVisible();

      // 6. Verify run1 snapshot remained IMMUTABLE while a new run2 captures the updated config
      const run1ReloadRes = await request.get(`${API_BASE_URL}/api/v1/sessions/${run1.id}`, {
        headers: { Authorization: `Bearer ${teacherAuth.sessionToken}` },
      });
      expect(run1ReloadRes.status()).toBe(200);
      const run1Reloaded = (await run1ReloadRes.json()) as SimulationSessionResponse;
      expect(run1Reloaded.resolved_llm_config?.['student_agent']).toMatchObject({
        model_name: 'gemini-4-neon',
        thinking_level: 'medium',
      });

      const run2CreateRes = await request.post(`${API_BASE_URL}/api/v1/sessions`, {
        headers: { Authorization: `Bearer ${teacherAuth.sessionToken}` },
        data: { scenario_id: linearSystems!.id, mode: 'classroom', orchestrator_backend: 'adk' },
      });
      expect(run2CreateRes.status()).toBe(201);
      const run2 = (await run2CreateRes.json()) as SimulationSessionResponse;
      expect(run2.resolved_llm_config?.['student_agent']).toMatchObject({
        model_name: 'gemini-helium',
        thinking_level: 'low',
      });

      // 7. Verify Admin global scenario creation is immediately visible to teachers (zero cache staleness)
      const globalScenarioName = `E2E Global Proportions ${uniqueSuffix()}`;
      await adminPage.goto('/app/admin/scenarios');
      await adminPage.getByRole('button', { name: /create new scenario/i }).click();
      const form = adminPage.locator('form.create-form');
      await form.getByLabel('Name').fill(globalScenarioName);
      await form.getByLabel('Description').fill('Proportional reasoning task.');
      await form.getByLabel('Overview').fill('Grade 7 proportional relationships.');
      await form.getByLabel('System Instructions').fill('Simulate a Grade 7 math classroom.');
      await form.getByLabel('Initial Prompt').fill('How can we tell if two ratios are equivalent?');
      await form.getByLabel('Teaching Objectives').fill('Press students to justify scaling.');
      await form.getByRole('button', { name: /create scenario/i }).click();
      await expect(adminPage.getByText('Scenario created successfully')).toBeVisible();

      const refreshedScenariosRes = await request.get(`${API_BASE_URL}/api/v1/scenario/get-all`, {
        headers: { Authorization: `Bearer ${teacherAuth.sessionToken}` },
      });
      const refreshedScenarios =
        (await refreshedScenariosRes.json()) as ScenarioWithOwnerResponse[];
      expect(refreshedScenarios.some((s) => s.name === globalScenarioName && s.is_global)).toBe(
        true,
      );

      // Clean up created global scenario via admin UI
      const createdRow = adminPage
        .locator('.scenarios-table tr')
        .filter({ hasText: globalScenarioName });
      await deleteRow(adminPage, createdRow, true);
      await expect(adminPage.getByText('Scenario deleted successfully')).toBeVisible();
    } finally {
      // Restore original LLM configs so subsequent tests observe deterministic defaults
      for (const cfg of initialConfigs) {
        await request.post(`${API_BASE_URL}/api/v1/llm-config`, {
          headers: { Authorization: `Bearer ${adminAuth.sessionToken}` },
          data: {
            agent_type: cfg.agent_type,
            llm_model_id: cfg.llm_model_id,
            thinking_level: cfg.thinking_level,
          },
        });
      }
      await adminContext.close();
    }
  });
});
