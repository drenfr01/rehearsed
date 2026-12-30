import { expect, Page, test } from '@playwright/test';
import type {
  AgentLlmConfigResponse,
  AgentLlmConfigUpdateRequest,
  LlmModelResponse,
} from '../src/app/core/api';
import {
  fulfillJson,
  makeDefaultAgentLlmConfigs,
  makeLlmModels,
  mockAuthRoutes,
  seedAuthSession,
} from './fixtures/api-mocks';
import { selectMatOption } from './fixtures/ui-helpers';

function configCard(page: Page, title: string) {
  return page.locator('.config-card').filter({
    has: page.locator('.config-title', { hasText: new RegExp(`^${title}$`) }),
  });
}

interface AppConfigMockOptions {
  configs?: AgentLlmConfigResponse[];
  initialLoadError?: { status: number; detail: string };
}

interface AppConfigMockState {
  recordedUpdates: AgentLlmConfigUpdateRequest[];
  nextError: { status: number; detail: string } | null;
}

async function setupAppConfigMocks(
  page: Page,
  options: AppConfigMockOptions = {},
): Promise<AppConfigMockState> {
  const models: LlmModelResponse[] = makeLlmModels();
  const configs: AgentLlmConfigResponse[] = options.configs ?? makeDefaultAgentLlmConfigs();
  const state: AppConfigMockState = { recordedUpdates: [], nextError: null };

  await seedAuthSession(page, true);
  await mockAuthRoutes(page, { isAdmin: true });

  await page.route('**/api/v1/llm-models', async (route) => {
    await fulfillJson(route, models);
  });

  await page.route('**/api/v1/llm-config', async (route) => {
    if (route.request().method() === 'GET') {
      if (options.initialLoadError) {
        await fulfillJson(
          route,
          { detail: options.initialLoadError.detail },
          options.initialLoadError.status,
        );
        return;
      }
      await fulfillJson(route, configs);
      return;
    }

    const body = route.request().postDataJSON() as AgentLlmConfigUpdateRequest;
    state.recordedUpdates.push(body);

    if (state.nextError) {
      const err = state.nextError;
      state.nextError = null;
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
    } else {
      configs.push(updated);
    }
    await fulfillJson(route, updated);
  });

  return state;
}

test.describe('Admin App Config (models & thinking_level clamping/rollback)', () => {
  test('renders all 6 roles, clamps thinking_level on model switch, and persists direct thinking_level updates', async ({
    page,
  }) => {
    const state = await setupAppConfigMocks(page);
    await page.goto('/app/admin/app-config');

    for (const label of [
      'Student Agent',
      'Student Choice Agent',
      'Voice Ingress',
      'Inline Feedback',
      'Summary Feedback',
      '1-on-1 Live Voice',
    ]) {
      await expect(configCard(page, label)).toBeVisible();
    }

    // Model switch with thinking_level clamping (Voice Ingress: helium/minimal -> neon/low)
    const voiceCard = configCard(page, 'Voice Ingress');
    await expect(voiceCard.getByRole('combobox', { name: 'Select model' })).toContainText(
      'gemini-helium',
    );
    await expect(voiceCard.getByRole('combobox', { name: 'Select thinking level' })).toContainText(
      'minimal',
    );

    await selectMatOption(page, voiceCard, 'Select model', 'gemini-4-neon');

    await expect(page.getByText('Voice Ingress updated to gemini-4-neon (low)')).toBeVisible();
    expect(state.recordedUpdates[0]).toEqual({
      agent_type: 'voice_ingress',
      llm_model_id: 2,
      thinking_level: 'low',
    });
    await expect(voiceCard.getByRole('combobox', { name: 'Select thinking level' })).toContainText(
      'low',
    );

    // Allowed thinking levels dropdown excludes 'minimal'
    await voiceCard.getByRole('combobox', { name: 'Select thinking level' }).click();
    await expect(page.getByRole('option', { name: 'minimal' })).toHaveCount(0);
    await expect(page.getByRole('option', { name: 'low' })).toBeVisible();
    await expect(page.getByRole('option', { name: 'medium' })).toBeVisible();
    await expect(page.getByRole('option', { name: 'high' })).toBeVisible();
    await page.keyboard.press('Escape');

    // Direct thinking_level update (Student Agent: helium/low -> helium/medium)
    const studentCard = configCard(page, 'Student Agent');
    await selectMatOption(page, studentCard, 'Select thinking level', 'medium');

    await expect(page.getByText('Student Agent updated to gemini-helium (medium)')).toBeVisible();
    expect(state.recordedUpdates[1]).toEqual({
      agent_type: 'student_agent',
      llm_model_id: 1,
      thinking_level: 'medium',
    });
  });

  test('rolls back UI state and shows backend detail on 422 and 500 update errors', async ({
    page,
  }) => {
    const state = await setupAppConfigMocks(page);
    await page.goto('/app/admin/app-config');

    // 422 validation error rollback (Summary Feedback: helium/medium -> high fails -> medium)
    const summaryCard = configCard(page, 'Summary Feedback');
    const validationDetail = "Thinking level 'high' is not supported for model 'gemini-helium'";
    state.nextError = { status: 422, detail: validationDetail };

    await selectMatOption(page, summaryCard, 'Select thinking level', 'high');
    await expect(page.getByText(validationDetail)).toBeVisible();
    await expect(
      summaryCard.getByRole('combobox', { name: 'Select thinking level' }),
    ).toContainText('medium');

    // 500 model-switch error rollback (Inline Feedback: helium/low -> neon fails -> helium/low)
    const inlineCard = configCard(page, 'Inline Feedback');
    state.nextError = { status: 500, detail: 'Database unavailable' };

    await selectMatOption(page, inlineCard, 'Select model', 'gemini-4-neon');
    await expect(page.getByText('Database unavailable')).toBeVisible();
    await expect(inlineCard.getByRole('combobox', { name: 'Select model' })).toContainText(
      'gemini-helium',
    );
    await expect(inlineCard.getByRole('combobox', { name: 'Select thinking level' })).toContainText(
      'low',
    );
  });

  test('shows error toast when initial config load fails', async ({ page }) => {
    await setupAppConfigMocks(page, {
      initialLoadError: { status: 500, detail: 'Config service offline' },
    });

    await page.goto('/app/admin/app-config');
    await expect(page.getByText('Failed to load LLM configuration')).toBeVisible();
    await expect(page.locator('.loading-container')).toHaveCount(0);
  });

  test('disables thinking_level selector for unconfigured role until a model is selected', async ({
    page,
  }) => {
    const configsWithoutVoice = makeDefaultAgentLlmConfigs().filter(
      (c) => c.agent_type !== 'voice_ingress',
    );
    const state = await setupAppConfigMocks(page, { configs: configsWithoutVoice });

    await page.goto('/app/admin/app-config');

    const voiceCard = configCard(page, 'Voice Ingress');
    const thinkingSelect = voiceCard.getByRole('combobox', { name: 'Select thinking level' });
    await expect(thinkingSelect).toHaveAttribute('aria-disabled', 'true');

    await selectMatOption(page, voiceCard, 'Select model', 'gemini-4-neon');
    await expect(page.getByText('Voice Ingress updated to gemini-4-neon (low)')).toBeVisible();
    expect(state.recordedUpdates[0]).toEqual({
      agent_type: 'voice_ingress',
      llm_model_id: 2,
      thinking_level: 'low',
    });
    await expect(thinkingSelect).toHaveAttribute('aria-disabled', 'false');
    await expect(thinkingSelect).toContainText('low');
  });
});
