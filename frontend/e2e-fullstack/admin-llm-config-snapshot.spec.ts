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
  bearerHeaders,
  deleteRow,
  deleteSimulationRunIfPresent,
  fillScenarioForm,
  loginAndExpectLanding,
  selectMatOption,
  uniqueSuffix,
} from './fixtures/e2e-helpers';

function configCard(page: Page, title: string) {
  return page.locator('.config-card').filter({
    has: page.locator('.config-title', { hasText: new RegExp(`^${title}$`) }),
  });
}

test.describe('Full-Stack Admin LLM Config & Global Scenario Visibility', () => {
  test('persists Admin LLM config changes, enforces 422 validation, and freezes per-run snapshots', async ({
    page,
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
    const adminHeaders = bearerHeaders(adminAuth.sessionToken);
    const teacherHeaders = bearerHeaders(teacherAuth.sessionToken);

    const models = (await (
      await request.get(`${API_BASE_URL}/api/v1/llm-models`, { headers: adminHeaders })
    ).json()) as LlmModelResponse[];
    const neonModel = models.find((m) => m.name === 'gemini-4-neon');
    expect(models.find((m) => m.name === 'gemini-helium')).toBeTruthy();
    expect(neonModel).toBeTruthy();

    const initialConfigs = (await (
      await request.get(`${API_BASE_URL}/api/v1/llm-config`, { headers: adminHeaders })
    ).json()) as AgentLlmConfigResponse[];

    let run1Id: string | null = null;
    let run2Id: string | null = null;

    try {
      await loginAndExpectLanding(page, E2E_ACCOUNTS.admin.email, E2E_ACCOUNTS.admin.password);
      await page.goto('/app/admin/app-config');

      for (const label of [
        'Student Agent',
        'Student Choice Agent',
        'Voice Ingress',
        'Inline Feedback',
        'Summary Feedback',
        '1-on-1 Live Voice',
      ]) {
        await expect(configCard(page, label)).toBeVisible({ timeout: 10000 });
      }

      // 1. Update Student Agent -> gemini-4-neon (medium) & Voice Ingress -> gemini-4-neon (clamped low)
      const studentCard = configCard(page, 'Student Agent');
      await selectMatOption(page, studentCard, 'Select model', 'gemini-4-neon');
      await expect(page.getByText(/Student Agent updated to gemini-4-neon/)).toBeVisible();
      await selectMatOption(page, studentCard, 'Select thinking level', 'medium');
      await expect(page.getByText('Student Agent updated to gemini-4-neon (medium)')).toBeVisible();

      const voiceCard = configCard(page, 'Voice Ingress');
      await selectMatOption(page, voiceCard, 'Select model', 'gemini-4-neon');
      await expect(page.getByText('Voice Ingress updated to gemini-4-neon (low)')).toBeVisible();

      // 2. Reload and confirm Postgres persistence
      await page.reload();
      await expect(
        configCard(page, 'Student Agent').getByRole('combobox', { name: 'Select model' }),
      ).toContainText('gemini-4-neon');
      await expect(
        configCard(page, 'Student Agent').getByRole('combobox', { name: 'Select thinking level' }),
      ).toContainText('medium');
      await expect(
        configCard(page, 'Voice Ingress').getByRole('combobox', { name: 'Select thinking level' }),
      ).toContainText('low');

      // 3. Backend rejects invalid (gemini-4-neon, minimal) pair with 422
      const invalidRes = await request.post(`${API_BASE_URL}/api/v1/llm-config`, {
        headers: adminHeaders,
        data: {
          agent_type: 'voice_ingress',
          llm_model_id: neonModel!.id,
          thinking_level: 'minimal',
        },
      });
      expect(invalidRes.status()).toBe(422);

      // 4. New run captures updated resolved_llm_config snapshot
      const scenarios = (await (
        await request.get(`${API_BASE_URL}/api/v1/scenario/get-all`, { headers: teacherHeaders })
      ).json()) as ScenarioWithOwnerResponse[];
      const linearSystems = scenarios.find((s) => s.name === 'Systems of Linear Equations');
      expect(linearSystems).toBeTruthy();

      const run1Res = await request.post(`${API_BASE_URL}/api/v1/sessions`, {
        headers: teacherHeaders,
        data: { scenario_id: linearSystems!.id, mode: 'classroom', orchestrator_backend: 'adk' },
      });
      expect(run1Res.status()).toBe(201);
      const run1 = (await run1Res.json()) as SimulationSessionResponse;
      run1Id = run1.id;

      expect(run1.resolved_llm_config?.['student_agent']).toMatchObject({
        model_name: 'gemini-4-neon',
        thinking_level: 'medium',
      });
      expect(run1.resolved_llm_config?.['voice_ingress']).toMatchObject({
        model_name: 'gemini-4-neon',
        thinking_level: 'low',
      });

      // 5. Switch Student Agent back to gemini-helium (low) via UI
      await selectMatOption(
        page,
        configCard(page, 'Student Agent'),
        'Select model',
        'gemini-helium',
      );
      await expect(page.getByText(/Student Agent updated to gemini-helium/)).toBeVisible();
      await selectMatOption(
        page,
        configCard(page, 'Student Agent'),
        'Select thinking level',
        'low',
      );
      await expect(page.getByText('Student Agent updated to gemini-helium (low)')).toBeVisible();

      // 6. Verify run1 snapshot stayed immutable while run2 captures the updated config
      const run1Reloaded = (await (
        await request.get(`${API_BASE_URL}/api/v1/sessions/${run1.id}`, { headers: teacherHeaders })
      ).json()) as SimulationSessionResponse;
      expect(run1Reloaded.resolved_llm_config?.['student_agent']).toMatchObject({
        model_name: 'gemini-4-neon',
        thinking_level: 'medium',
      });

      const run2Res = await request.post(`${API_BASE_URL}/api/v1/sessions`, {
        headers: teacherHeaders,
        data: { scenario_id: linearSystems!.id, mode: 'classroom', orchestrator_backend: 'adk' },
      });
      expect(run2Res.status()).toBe(201);
      const run2 = (await run2Res.json()) as SimulationSessionResponse;
      run2Id = run2.id;
      expect(run2.resolved_llm_config?.['student_agent']).toMatchObject({
        model_name: 'gemini-helium',
        thinking_level: 'low',
      });
    } finally {
      await deleteSimulationRunIfPresent(request, teacherAuth.sessionToken, run1Id);
      await deleteSimulationRunIfPresent(request, teacherAuth.sessionToken, run2Id);
      for (const cfg of initialConfigs) {
        await request.post(`${API_BASE_URL}/api/v1/llm-config`, {
          headers: adminHeaders,
          data: {
            agent_type: cfg.agent_type,
            llm_model_id: cfg.llm_model_id,
            thinking_level: cfg.thinking_level,
          },
        });
      }
    }
  });

  test('reflects Admin global scenario creation and deletion immediately to teachers', async ({
    page,
    request,
  }) => {
    const globalScenarioName = `E2E Global Proportions ${uniqueSuffix()}`;
    const teacherAuth = await apiLoginAndCreateSession(
      request,
      E2E_ACCOUNTS.teacherAlpha.email,
      E2E_ACCOUNTS.teacherAlpha.password,
    );
    const adminAuth = await apiLoginAndCreateSession(
      request,
      E2E_ACCOUNTS.admin.email,
      E2E_ACCOUNTS.admin.password,
    );
    let createdScenarioId: number | null = null;

    try {
      await loginAndExpectLanding(page, E2E_ACCOUNTS.admin.email, E2E_ACCOUNTS.admin.password);
      await page.goto('/app/admin/scenarios');
      await page.getByRole('button', { name: /create new scenario/i }).click();

      await fillScenarioForm(page.locator('form.create-form'), {
        name: globalScenarioName,
        description: 'Proportional reasoning task.',
        overview: 'Grade 7 proportional relationships.',
        systemInstructions: 'Simulate a Grade 7 math classroom.',
        initialPrompt: 'How can we tell if two ratios are equivalent?',
        teachingObjectives: 'Press students to justify scaling.',
      });
      await page
        .locator('form.create-form')
        .getByRole('button', { name: /create scenario/i })
        .click();
      await expect(page.getByText('Scenario created successfully')).toBeVisible();

      const refreshedScenarios = (await (
        await request.get(`${API_BASE_URL}/api/v1/scenario/get-all`, {
          headers: bearerHeaders(teacherAuth.sessionToken),
        })
      ).json()) as ScenarioWithOwnerResponse[];
      const match = refreshedScenarios.find((s) => s.name === globalScenarioName && s.is_global);
      expect(match).toBeTruthy();
      createdScenarioId = match!.id;

      const createdRow = page
        .locator('.scenarios-table tr')
        .filter({ hasText: globalScenarioName });
      await deleteRow(page, createdRow, true);
      await expect(page.getByText('Scenario deleted successfully')).toBeVisible();
      createdScenarioId = null;
    } finally {
      if (createdScenarioId !== null) {
        await request.delete(`${API_BASE_URL}/api/v1/admin/scenarios/${createdScenarioId}`, {
          headers: bearerHeaders(adminAuth.sessionToken),
        });
      }
    }
  });
});
