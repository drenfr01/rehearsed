import { expect, Page, test } from '@playwright/test';
import type {
  AgentLlmConfigResponse,
  AgentLlmConfigUpdateRequest,
  LlmModelResponse,
} from '../src/app/core/api';
import {
  fulfillJson,
  loginThroughUi,
  makeDefaultAgentLlmConfigs,
  makeLlmModels,
  mockAuthRoutes,
} from './fixtures/api-mocks';

function configCard(page: Page, title: string) {
  return page.locator('.config-card').filter({
    has: page.locator('.config-title', { hasText: new RegExp(`^${title}$`) }),
  });
}

test.describe('Admin App Config (models & thinking_level clamping/rollback)', () => {
  test('renders roles, clamps thinking_level on model switch, updates thinking_level, and rolls back on errors', async ({
    page,
  }) => {
    const models: LlmModelResponse[] = makeLlmModels();
    const configs: AgentLlmConfigResponse[] = makeDefaultAgentLlmConfigs();
    const recordedUpdates: AgentLlmConfigUpdateRequest[] = [];
    let nextError: { status: number; detail: string } | null = null;

    await mockAuthRoutes(page, { isAdmin: true });

    await page.route('**/api/v1/llm-models', async (route) => {
      await fulfillJson(route, models);
    });

    await page.route('**/api/v1/llm-config', async (route) => {
      if (route.request().method() === 'GET') {
        await fulfillJson(route, configs);
        return;
      }

      const body = route.request().postDataJSON() as AgentLlmConfigUpdateRequest;
      recordedUpdates.push(body);

      if (nextError) {
        const err = nextError;
        nextError = null;
        await fulfillJson(route, { detail: err.detail }, err.status);
        return;
      }

      const model = models.find((m) => m.id === body.llm_model_id);
      if (!model) {
        await fulfillJson(route, { detail: 'Unknown model' }, 404);
        return;
      }

      const existing = configs.find((c) => c.agent_type === body.agent_type);
      const updated: AgentLlmConfigResponse = {
        agent_type: body.agent_type,
        llm_model_id: model.id,
        llm_model_name: model.name,
        thinking_level: body.thinking_level ?? existing?.thinking_level ?? 'low',
      };
      if (existing) {
        Object.assign(existing, updated);
      }
      await fulfillJson(route, updated);
    });

    await loginThroughUi(page, 'admin@example.com', 'AdminPassword123!');
    await expect(page).toHaveURL(/\/app\/scenario-selection/);

    await page.getByRole('link', { name: /admin dashboard/i }).click();
    await expect(page).toHaveURL(/\/app\/admin$/);
    await page.getByRole('link', { name: /app config/i }).click();
    await expect(page).toHaveURL(/\/app\/admin\/app-config$/);

    // Verify all 5 role cards render
    for (const label of [
      'Student Agent',
      'Student Choice Agent',
      'Voice Ingress',
      'Inline Feedback',
      'Summary Feedback',
    ]) {
      await expect(configCard(page, label)).toBeVisible();
    }

    // 1. Model switch with thinking_level clamping (Voice Ingress: helium/minimal -> neon/low)
    const voiceCard = configCard(page, 'Voice Ingress');
    await expect(voiceCard.getByRole('combobox', { name: 'Select model' })).toContainText(
      'gemini-helium',
    );
    await expect(voiceCard.getByRole('combobox', { name: 'Select thinking level' })).toContainText(
      'minimal',
    );

    await voiceCard.getByRole('combobox', { name: 'Select model' }).click();
    await page.getByRole('option', { name: 'gemini-4-neon' }).click();

    await expect(page.getByText('Voice Ingress updated to gemini-4-neon (low)')).toBeVisible();
    expect(recordedUpdates[0]).toEqual({
      agent_type: 'voice_ingress',
      llm_model_id: 2,
      thinking_level: 'low',
    });
    await expect(voiceCard.getByRole('combobox', { name: 'Select thinking level' })).toContainText(
      'low',
    );

    // Confirm allowed thinking levels dropdown excludes 'minimal'
    await voiceCard.getByRole('combobox', { name: 'Select thinking level' }).click();
    await expect(page.getByRole('option', { name: 'minimal' })).toHaveCount(0);
    await expect(page.getByRole('option', { name: 'low' })).toBeVisible();
    await expect(page.getByRole('option', { name: 'medium' })).toBeVisible();
    await expect(page.getByRole('option', { name: 'high' })).toBeVisible();
    await page.keyboard.press('Escape');

    // 2. Direct thinking_level update (Student Agent: helium/low -> helium/medium)
    const studentCard = configCard(page, 'Student Agent');
    await studentCard.getByRole('combobox', { name: 'Select thinking level' }).click();
    await page.getByRole('option', { name: 'medium' }).click();

    await expect(page.getByText('Student Agent updated to gemini-helium (medium)')).toBeVisible();
    expect(recordedUpdates[1]).toEqual({
      agent_type: 'student_agent',
      llm_model_id: 1,
      thinking_level: 'medium',
    });

    // 3. 422 validation error rollback (Summary Feedback: helium/medium -> high fails -> medium)
    const summaryCard = configCard(page, 'Summary Feedback');
    const validationDetail = "Thinking level 'high' is not supported for model 'gemini-helium'";
    nextError = { status: 422, detail: validationDetail };

    await summaryCard.getByRole('combobox', { name: 'Select thinking level' }).click();
    await page.getByRole('option', { name: 'high' }).click();

    await expect(page.getByText(validationDetail)).toBeVisible();
    await expect(
      summaryCard.getByRole('combobox', { name: 'Select thinking level' }),
    ).toContainText('medium');

    // 4. 500 model-switch error rollback (Inline Feedback: helium/low -> neon fails -> helium/low)
    const inlineCard = configCard(page, 'Inline Feedback');
    nextError = { status: 500, detail: 'Database unavailable' };

    await inlineCard.getByRole('combobox', { name: 'Select model' }).click();
    await page.getByRole('option', { name: 'gemini-4-neon' }).click();

    await expect(page.getByText('Database unavailable')).toBeVisible();
    await expect(inlineCard.getByRole('combobox', { name: 'Select model' })).toContainText(
      'gemini-helium',
    );
    await expect(inlineCard.getByRole('combobox', { name: 'Select thinking level' })).toContainText(
      'low',
    );
  });
});
