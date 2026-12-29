import { expect, Page, test } from '@playwright/test';
import type { ScenarioWithOwnerResponse } from '../src/app/core/api';
import {
  fulfillJson,
  makeAgent,
  makeFeedback,
  makePersonality,
  makeScenario,
  makeScenarioAdmin,
  makeVoices,
  mockAuthRoutes,
  seedAuthSession,
} from './fixtures/api-mocks';
import {
  type ContentCrudStore,
  consumePlannedError,
  registerContentCrudRoutes,
} from './fixtures/content-crud-mocks';
import { deleteRow, openRowEditDialog, selectMatOption } from './fixtures/ui-helpers';

interface UserContentStore extends ContentCrudStore {
  allScenarios: ScenarioWithOwnerResponse[];
}

function createInitialStore(): UserContentStore {
  const globalScenario = makeScenario({
    id: 1,
    name: 'Fish Tank',
    is_global: true,
    owner_id: null,
  });
  const existingLocal = makeScenarioAdmin({
    id: 2,
    name: 'My Fractions Task',
    is_global: false,
    owner_id: 2,
  });
  const localPersonality = makePersonality({
    id: 10,
    name: 'Eager',
    is_global: false,
    owner_id: 2,
  });

  return {
    allScenarios: [globalScenario, existingLocal],
    scenarios: [existingLocal],
    personalities: [localPersonality],
    agents: [
      makeAgent({
        id: 'my-agent-nora',
        name: 'Nora',
        scenario_id: existingLocal.id,
        agent_personality_id: localPersonality.id,
        agent_personality: localPersonality,
        is_global: false,
        owner_id: 2,
      }),
    ],
    feedbacks: [
      makeFeedback({
        id: 10,
        scenario_id: existingLocal.id,
        objective: 'Check fraction equivalence reasoning.',
        is_global: false,
        owner_id: 2,
      }),
    ],
    nextScenarioId: 3,
    nextPersonalityId: 11,
    nextFeedbackId: 11,
    recordedRequests: [],
    nextError: null,
  };
}

async function registerScenarioCopyRoute(page: Page, store: UserContentStore): Promise<void> {
  await page.route('**/api/v1/user-content/scenarios/*/copy', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^\/api\/v1\/user-content/, '');
    const method = route.request().method();

    const plannedError = consumePlannedError(store, method, path);
    if (plannedError) {
      store.recordedRequests.push({ method, path, body: undefined });
      await fulfillJson(route, { detail: plannedError.detail }, plannedError.status);
      return;
    }

    const match = path.match(/^\/scenarios\/(\d+)\/copy$/);
    if (!match || method !== 'POST') {
      await route.fallback();
      return;
    }

    const sourceId = Number(match[1]);
    const source = store.allScenarios.find((s) => s.id === sourceId);
    if (!source) {
      await fulfillJson(route, { detail: `Scenario ${sourceId} not found` }, 404);
      return;
    }

    const copied = makeScenarioAdmin({
      ...source,
      id: store.nextScenarioId++,
      name: `${source.name} (Copy)`,
      created_at: source.created_at ?? '2026-01-01T00:00:00Z',
      owner_id: 2,
      is_global: false,
    });
    store.scenarios.push(copied);
    store.allScenarios.push(copied);
    store.recordedRequests.push({ method, path, body: undefined });
    await fulfillJson(route, copied, 201);
  });
}

async function setupUserContentMocks(page: Page, store: UserContentStore): Promise<void> {
  const voices = makeVoices();

  await seedAuthSession(page, false);
  // Register catch-all abort via mockAuthRoutes first, then CRUD routes, then specialized copy route.
  await mockAuthRoutes(page, {
    isAdmin: false,
    scenarios: () => store.allScenarios,
    agents: () => store.agents,
  });

  await page.route('**/api/v1/user-content/agent-voices', async (route) => {
    await fulfillJson(route, voices);
  });

  await registerContentCrudRoutes(page, '/api/v1/user-content', store, {
    ownerId: 2,
    isGlobal: false,
  });
  await registerScenarioCopyRoute(page, store);
}

test.describe('User-Local Content Create, Edit, Delete & Copy Flows', () => {
  test('copies a global scenario from Scenario Selection, handles copy error, and shows copy under My Scenarios', async ({
    page,
  }) => {
    const store = createInitialStore();
    await setupUserContentMocks(page, store);

    await page.goto('/app/scenario-selection');

    await expect(page.getByRole('link', { name: /admin dashboard/i })).toBeHidden();
    await expect(page.getByRole('link', { name: /my content/i })).toBeVisible();

    const globalCard = page.locator('.scenario-card').filter({ hasText: 'Fish Tank' });
    const localCard = page.locator('.scenario-card').filter({ hasText: 'My Fractions Task' });
    const copyButton = globalCard.getByRole('button', { name: /copy to my scenarios/i });
    await expect(copyButton).toBeVisible();
    await expect(localCard.getByRole('button', { name: /copy to my scenarios/i })).toHaveCount(0);

    // Failed copy displays error toast and resets button state
    store.nextError = {
      method: 'POST',
      path: '/scenarios/1/copy',
      status: 400,
      detail: 'Copy limit reached',
    };
    await copyButton.click();
    await expect(page.getByText('Copy limit reached')).toBeVisible();
    await expect(copyButton).toBeEnabled();

    // Successful copy reloads grid and appears under My Scenarios
    await copyButton.click();
    await expect(page.getByText('Copied "Fish Tank" to My Scenarios')).toBeVisible();
    const copiedCard = page.locator('.scenario-card').filter({ hasText: 'Fish Tank (Copy)' });
    await expect(copiedCard).toBeVisible();
    await expect(copiedCard.locator('.scenario-type-badge.local')).toBeVisible();

    await page.getByRole('link', { name: /my content/i }).click();
    await expect(page).toHaveURL(/\/app\/my-content$/);
    await page.getByRole('link', { name: /my scenarios/i }).click();
    await expect(page).toHaveURL(/\/app\/my-content\/scenarios$/);
    await expect(
      page.locator('.scenarios-table tr').filter({ hasText: 'Fish Tank (Copy)' }),
    ).toBeVisible();
  });

  test('manages My Scenarios CRUD with error handling, edit validation, and delete confirm/dismiss', async ({
    page,
  }) => {
    const store = createInitialStore();
    await setupUserContentMocks(page, store);

    await page.goto('/app/my-content/scenarios');

    // Surface 400 error without corrupting list state
    store.nextError = {
      method: 'POST',
      path: '/scenarios',
      status: 400,
      detail: 'Duplicate scenario name',
    };
    await page.getByRole('button', { name: /create new scenario/i }).click();
    const form = page.locator('form.create-form');
    await form.getByLabel('Name').fill('My Fractions Task');
    await form.getByLabel('Description').fill('Duplicate description text.');
    await form.getByLabel('Overview').fill('Duplicate overview text.');
    await form.getByLabel('System Instructions').fill('Duplicate system instructions.');
    await form.getByLabel('Initial Prompt').fill('Initial duplicate prompt');
    await form.getByLabel('Teaching Objectives').fill('Duplicate objectives');
    await form.getByRole('button', { name: /create scenario/i }).click();

    await expect(page.getByText('Duplicate scenario name')).toBeVisible();
    await expect(page.locator('.scenarios-table tbody tr')).toHaveCount(1);

    // Create scenario successfully
    await form.getByLabel('Name').fill('Ratio Tables');
    await form.getByRole('button', { name: /create scenario/i }).click();
    await expect(page.getByText('Scenario created successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'POST',
      path: '/scenarios',
      body: { name: 'Ratio Tables' },
    });

    const ratioRow = page.locator('.scenarios-table tr').filter({ hasText: 'Ratio Tables' });
    await expect(ratioRow).toBeVisible();

    // EditScenarioDialog validation + Cancel sends no PUT
    let dialog = await openRowEditDialog(page, ratioRow);
    await dialog.getByLabel('Name').fill('X');
    await dialog.getByLabel('Name').blur();
    await expect(dialog.getByRole('button', { name: /save changes/i })).toBeDisabled();
    await dialog.getByRole('button', { name: /cancel/i }).click();
    expect(store.recordedRequests.some((r) => r.method === 'PUT')).toBe(false);

    // EditScenarioDialog save asserts payload
    dialog = await openRowEditDialog(page, ratioRow);
    await dialog.getByLabel('Name').fill('Ratio Tables Edited');
    await dialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Scenario updated successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'PUT',
      path: '/scenarios/3',
      body: { name: 'Ratio Tables Edited' },
    });

    const editedRow = page
      .locator('.scenarios-table tr')
      .filter({ hasText: 'Ratio Tables Edited' });
    await expect(editedRow).toBeVisible();

    // Dismiss delete keeps row; accept removes row
    await deleteRow(page, editedRow, false);
    await expect(editedRow).toBeVisible();
    expect(store.recordedRequests.some((r) => r.method === 'DELETE')).toBe(false);

    await deleteRow(page, editedRow, true);
    await expect(page.getByText('Scenario deleted successfully')).toBeVisible();
    await expect(editedRow).toHaveCount(0);
  });

  test('manages My Personalities CRUD and asserts payloads and row removal', async ({ page }) => {
    const store = createInitialStore();
    await setupUserContentMocks(page, store);

    await page.goto('/app/my-content/personalities');

    await page.getByRole('button', { name: /create new personality/i }).click();
    const form = page.locator('form.create-form');
    await form.getByLabel('Name').fill('Playful');
    await form.getByLabel('Personality Description').fill('Uses humor and everyday examples.');
    await form.getByRole('button', { name: /create personality/i }).click();
    await expect(page.getByText('Agent personality created successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toEqual({
      method: 'POST',
      path: '/agent-personalities',
      body: {
        name: 'Playful',
        personality_description: 'Uses humor and everyday examples.',
      },
    });

    const row = page.locator('.data-table tr').filter({ hasText: 'Playful' });
    const dialog = await openRowEditDialog(page, row);
    await dialog.getByLabel('Name').fill('Playful & Curious');
    await dialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Agent personality updated successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'PUT',
      path: '/agent-personalities/11',
      body: { name: 'Playful & Curious' },
    });

    const updatedRow = page.locator('.data-table tr').filter({ hasText: 'Playful & Curious' });
    await expect(updatedRow).toBeVisible();

    await deleteRow(page, updatedRow);
    await expect(page.getByText('Agent personality deleted successfully')).toBeVisible();
    await expect(updatedRow).toHaveCount(0);
  });

  test('manages My Agents CRUD and asserts payloads and row removal', async ({ page }) => {
    const store = createInitialStore();
    await setupUserContentMocks(page, store);

    await page.goto('/app/my-content/agents');

    await page.getByRole('button', { name: /create new agent/i }).click();
    const form = page.locator('form.create-form');
    await form.getByLabel('Agent ID').fill('my-agent-sam');
    await form.getByLabel('Name').fill('Sam');
    await selectMatOption(page, form, 'Scenario', 'My Fractions Task');
    await selectMatOption(page, form, 'Personality', 'Eager');
    await selectMatOption(page, form, 'Voice', 'Aoede');
    await form.getByRole('button', { name: /create agent/i }).click();
    await expect(page.getByText('Agent created successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'POST',
      path: '/agents',
      body: {
        id: 'my-agent-sam',
        name: 'Sam',
        scenario_id: 2,
        agent_personality_id: 10,
        voice: 'Aoede',
      },
    });

    const row = page.locator('.data-table tr').filter({ hasText: 'Sam' });
    const dialog = await openRowEditDialog(page, row);
    await dialog.getByLabel('Name').fill('Sam Edited');
    await dialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Agent updated successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'PUT',
      path: '/agents/my-agent-sam',
      body: { name: 'Sam Edited', voice: 'Aoede' },
    });

    const updatedRow = page.locator('.data-table tr').filter({ hasText: 'Sam Edited' });
    await expect(updatedRow).toBeVisible();

    await deleteRow(page, updatedRow);
    await expect(page.getByText('Agent deleted successfully')).toBeVisible();
    await expect(updatedRow).toHaveCount(0);
  });

  test('manages My Feedback CRUD and asserts payloads and row removal', async ({ page }) => {
    const store = createInitialStore();
    await setupUserContentMocks(page, store);

    await page.goto('/app/my-content/feedback');

    await page.getByRole('button', { name: /create new feedback/i }).click();
    const form = page.locator('form.create-form');
    await selectMatOption(page, form, 'Feedback Type', 'Summary');
    await selectMatOption(page, form, 'Scenario', 'My Fractions Task');
    await form.getByLabel('Objective').fill('Reflect on equivalence talk moves.');
    await form.getByLabel('Instructions').fill('Provide clear summary bullets.');
    await form.getByLabel('Constraints').fill('Be encouraging.');
    await form.getByLabel('Context').fill('Fraction lesson rehearsal.');
    await form.getByRole('button', { name: /create feedback/i }).click();
    await expect(page.getByText('Feedback created successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'POST',
      path: '/feedback',
      body: {
        feedback_type: 'summary',
        scenario_id: 2,
        objective: 'Reflect on equivalence talk moves.',
        instructions: 'Provide clear summary bullets.',
        constraints: 'Be encouraging.',
        context: 'Fraction lesson rehearsal.',
      },
    });

    const row = page
      .locator('.data-table tr')
      .filter({ hasText: 'Reflect on equivalence talk moves.' });
    const dialog = await openRowEditDialog(page, row);
    await dialog.getByLabel('Objective').fill('Reflect on student justifications.');
    await dialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Feedback updated successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'PUT',
      path: '/feedback/11',
      body: { objective: 'Reflect on student justifications.' },
    });

    const updatedRow = page
      .locator('.data-table tr')
      .filter({ hasText: 'Reflect on student justifications.' });
    await expect(updatedRow).toBeVisible();

    await deleteRow(page, updatedRow);
    await expect(page.getByText('Feedback deleted successfully')).toBeVisible();
    await expect(updatedRow).toHaveCount(0);
  });
});
