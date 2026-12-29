import { expect, Page, test } from '@playwright/test';
import type {
  AgentCreate,
  AgentPersonalityCreate,
  AgentPersonalityResponse,
  AgentPersonalityUpdate,
  AgentResponse,
  AgentUpdate,
  DeleteAgentPersonalityResponse,
  DeleteAgentResponse,
  DeleteFeedbackResponse,
  DeleteScenarioResponse,
  FeedbackCreate,
  FeedbackResponse,
  FeedbackUpdate,
  ScenarioCreateRequest,
  ScenarioUpdateRequest,
  ScenarioWithOwnerResponse,
} from '../src/app/core/api';
import {
  fulfillJson,
  loginThroughUi,
  makeAgent,
  makeFeedback,
  makePersonality,
  makeScenario,
  makeVoices,
  mockAuthRoutes,
} from './fixtures/api-mocks';

interface UserContentStore {
  allScenarios: ScenarioWithOwnerResponse[];
  myScenarios: ScenarioWithOwnerResponse[];
  myPersonalities: AgentPersonalityResponse[];
  myAgents: AgentResponse[];
  myFeedbacks: FeedbackResponse[];
  nextScenarioId: number;
  nextPersonalityId: number;
  nextFeedbackId: number;
  failNextScenarioCreate: string | null;
}

function createInitialStore(): UserContentStore {
  const globalScenario = makeScenario({
    id: 1,
    name: 'Fish Tank',
    is_global: true,
    owner_id: null,
  });
  const existingLocal = makeScenario({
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
    myScenarios: [existingLocal],
    myPersonalities: [localPersonality],
    myAgents: [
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
    myFeedbacks: [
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
    failNextScenarioCreate: null,
  };
}

async function setupUserContentMocks(page: Page, store: UserContentStore): Promise<void> {
  const voices = makeVoices();

  await mockAuthRoutes(page, {
    isAdmin: false,
    scenarios: store.allScenarios,
    agents: store.myAgents,
  });

  await page.route('**/api/v1/user-content/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.replace(/^\/api\/v1\/user-content/, '');
    const method = req.method();

    if (path === '/agent-voices' && method === 'GET') {
      await fulfillJson(route, voices);
      return;
    }

    // Scenarios
    if (path === '/scenarios' && method === 'GET') {
      await fulfillJson(route, store.myScenarios);
      return;
    }
    if (path === '/scenarios' && method === 'POST') {
      if (store.failNextScenarioCreate) {
        const detail = store.failNextScenarioCreate;
        store.failNextScenarioCreate = null;
        await fulfillJson(route, { detail }, 400);
        return;
      }
      const body = req.postDataJSON() as ScenarioCreateRequest;
      const created = makeScenario({
        ...body,
        id: store.nextScenarioId++,
        owner_id: 2,
        is_global: false,
      });
      store.myScenarios.push(created);
      store.allScenarios.push(created);
      await fulfillJson(route, created, 201);
      return;
    }
    const copyScenarioMatch = path.match(/^\/scenarios\/(\d+)\/copy$/);
    if (copyScenarioMatch && method === 'POST') {
      const sourceId = Number(copyScenarioMatch[1]);
      const source = store.allScenarios.find((s) => s.id === sourceId)!;
      const copied = makeScenario({
        ...source,
        id: store.nextScenarioId++,
        name: `${source.name} (Copy)`,
        owner_id: 2,
        is_global: false,
      });
      store.myScenarios.push(copied);
      store.allScenarios.push(copied);
      await fulfillJson(route, copied, 201);
      return;
    }
    const scenarioMatch = path.match(/^\/scenarios\/(\d+)$/);
    if (scenarioMatch && method === 'PUT') {
      const id = Number(scenarioMatch[1]);
      const body = req.postDataJSON() as ScenarioUpdateRequest;
      const scenario = store.myScenarios.find((s) => s.id === id)!;
      Object.assign(
        scenario,
        Object.fromEntries(Object.entries(body).filter(([, v]) => v !== null && v !== undefined)),
      );
      await fulfillJson(route, scenario);
      return;
    }
    if (scenarioMatch && method === 'DELETE') {
      const id = Number(scenarioMatch[1]);
      store.myScenarios = store.myScenarios.filter((s) => s.id !== id);
      store.allScenarios = store.allScenarios.filter((s) => s.id !== id);
      const res: DeleteScenarioResponse = { message: 'Scenario deleted' };
      await fulfillJson(route, res);
      return;
    }

    // Personalities
    if (path === '/agent-personalities' && method === 'GET') {
      await fulfillJson(route, store.myPersonalities);
      return;
    }
    if (path === '/agent-personalities' && method === 'POST') {
      const body = req.postDataJSON() as AgentPersonalityCreate;
      const created = makePersonality({
        ...body,
        id: store.nextPersonalityId++,
        owner_id: 2,
        is_global: false,
      });
      store.myPersonalities.push(created);
      await fulfillJson(route, created, 201);
      return;
    }
    const personalityMatch = path.match(/^\/agent-personalities\/(\d+)$/);
    if (personalityMatch && method === 'PUT') {
      const id = Number(personalityMatch[1]);
      const body = req.postDataJSON() as AgentPersonalityUpdate;
      const personality = store.myPersonalities.find((p) => p.id === id)!;
      if (body.name) personality.name = body.name;
      if (body.personality_description) {
        personality.personality_description = body.personality_description;
      }
      await fulfillJson(route, personality);
      return;
    }
    if (personalityMatch && method === 'DELETE') {
      const id = Number(personalityMatch[1]);
      store.myPersonalities = store.myPersonalities.filter((p) => p.id !== id);
      const res: DeleteAgentPersonalityResponse = { message: 'Personality deleted' };
      await fulfillJson(route, res);
      return;
    }

    // Agents
    if (path === '/agents' && method === 'GET') {
      await fulfillJson(route, store.myAgents);
      return;
    }
    if (path === '/agents' && method === 'POST') {
      const body = req.postDataJSON() as AgentCreate;
      const created = makeAgent({ ...body, owner_id: 2, is_global: false });
      store.myAgents.push(created);
      await fulfillJson(route, created, 201);
      return;
    }
    const agentMatch = path.match(/^\/agents\/([^/]+)$/);
    if (agentMatch && method === 'PUT') {
      const id = decodeURIComponent(agentMatch[1]);
      const body = req.postDataJSON() as AgentUpdate;
      const agent = store.myAgents.find((a) => a.id === id)!;
      Object.assign(
        agent,
        Object.fromEntries(Object.entries(body).filter(([, v]) => v !== null && v !== undefined)),
      );
      await fulfillJson(route, agent);
      return;
    }
    if (agentMatch && method === 'DELETE') {
      const id = decodeURIComponent(agentMatch[1]);
      store.myAgents = store.myAgents.filter((a) => a.id !== id);
      const res: DeleteAgentResponse = { message: 'Agent deleted' };
      await fulfillJson(route, res);
      return;
    }

    // Feedback
    if (path === '/feedback' && method === 'GET') {
      await fulfillJson(route, store.myFeedbacks);
      return;
    }
    if (path === '/feedback' && method === 'POST') {
      const body = req.postDataJSON() as FeedbackCreate;
      const created = makeFeedback({
        ...body,
        output_format: body.output_format ?? '',
        id: store.nextFeedbackId++,
        owner_id: 2,
        is_global: false,
      });
      store.myFeedbacks.push(created);
      await fulfillJson(route, created, 201);
      return;
    }
    const feedbackMatch = path.match(/^\/feedback\/(\d+)$/);
    if (feedbackMatch && method === 'PUT') {
      const id = Number(feedbackMatch[1]);
      const body = req.postDataJSON() as FeedbackUpdate;
      const feedback = store.myFeedbacks.find((f) => f.id === id)!;
      Object.assign(
        feedback,
        Object.fromEntries(Object.entries(body).filter(([, v]) => v !== null && v !== undefined)),
      );
      await fulfillJson(route, feedback);
      return;
    }
    if (feedbackMatch && method === 'DELETE') {
      const id = Number(feedbackMatch[1]);
      store.myFeedbacks = store.myFeedbacks.filter((f) => f.id !== id);
      const res: DeleteFeedbackResponse = { message: 'Feedback deleted' };
      await fulfillJson(route, res);
      return;
    }

    await route.abort();
  });
}

test.describe('User-Local Content Create, Edit, Delete & Copy Flows', () => {
  test('copies a global scenario from Scenario Selection and manages it under My Scenarios', async ({
    page,
  }) => {
    const store = createInitialStore();
    await setupUserContentMocks(page, store);

    await loginThroughUi(page, 'teacher@example.com', 'ValidPassword123!');
    await expect(page).toHaveURL(/\/app\/scenario-selection/);

    // Non-admin header assertions
    await expect(page.getByRole('link', { name: /admin dashboard/i })).toBeHidden();
    await expect(page.getByRole('link', { name: /my content/i })).toBeVisible();

    // Only global card displays Copy to My Scenarios button
    const globalCard = page.locator('.scenario-card').filter({ hasText: 'Fish Tank' });
    const localCard = page.locator('.scenario-card').filter({ hasText: 'My Fractions Task' });
    await expect(globalCard.getByRole('button', { name: /copy to my scenarios/i })).toBeVisible();
    await expect(localCard.getByRole('button', { name: /copy to my scenarios/i })).toHaveCount(0);

    // Copy global scenario and confirm reload shows the new My Scenario card
    await globalCard.getByRole('button', { name: /copy to my scenarios/i }).click();
    await expect(page.getByText('Copied "Fish Tank" to My Scenarios')).toBeVisible();
    const copiedCard = page.locator('.scenario-card').filter({ hasText: 'Fish Tank (Copy)' });
    await expect(copiedCard).toBeVisible();
    await expect(copiedCard.locator('.scenario-type-badge.local')).toBeVisible();

    // Verify copied scenario appears under My Content -> My Scenarios
    await page.getByRole('link', { name: /my content/i }).click();
    await expect(page).toHaveURL(/\/app\/my-content$/);
    await page.getByRole('link', { name: /my scenarios/i }).click();
    await expect(page).toHaveURL(/\/app\/my-content\/scenarios$/);
    await expect(
      page.locator('.scenarios-table tr').filter({ hasText: 'Fish Tank (Copy)' }),
    ).toBeVisible();

    // Surface 400 error without corrupting list state
    store.failNextScenarioCreate = 'Duplicate scenario name';
    await page.getByRole('button', { name: /create new scenario/i }).click();
    const scenarioForm = page.locator('form.create-form');
    await scenarioForm.getByLabel('Name').fill('Fish Tank (Copy)');
    await scenarioForm.getByLabel('Description').fill('Duplicate description text.');
    await scenarioForm.getByLabel('Overview').fill('Duplicate overview text.');
    await scenarioForm.getByLabel('System Instructions').fill('Duplicate system instructions.');
    await scenarioForm.getByLabel('Initial Prompt').fill('Initial duplicate prompt');
    await scenarioForm.getByLabel('Teaching Objectives').fill('Duplicate objectives');
    await scenarioForm.getByRole('button', { name: /create scenario/i }).click();

    await expect(page.getByText('Duplicate scenario name')).toBeVisible();
    await expect(page.locator('.scenarios-table tbody tr')).toHaveCount(2);

    // Create scenario successfully
    await scenarioForm.getByLabel('Name').fill('Ratio Tables');
    await scenarioForm.getByRole('button', { name: /create scenario/i }).click();
    await expect(page.getByText('Scenario created successfully')).toBeVisible();
    const ratioRow = page.locator('.scenarios-table tr').filter({ hasText: 'Ratio Tables' });
    await expect(ratioRow).toBeVisible();

    // Edit via EditScenarioDialog
    await ratioRow.getByRole('button').filter({ hasText: 'edit' }).click();
    const scenarioDialog = page.getByRole('dialog');
    await scenarioDialog.getByLabel('Name').fill('Ratio Tables Edited');
    await scenarioDialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Scenario updated successfully')).toBeVisible();

    // Delete scenario
    page.once('dialog', (d) => d.accept());
    await page
      .locator('.scenarios-table tr')
      .filter({ hasText: 'Ratio Tables Edited' })
      .getByRole('button')
      .filter({ hasText: 'delete' })
      .click();
    await expect(page.getByText('Scenario deleted successfully')).toBeVisible();
  });

  test('creates, edits, and deletes user personalities, agents, and feedback', async ({ page }) => {
    const store = createInitialStore();
    await setupUserContentMocks(page, store);

    await loginThroughUi(page, 'teacher@example.com', 'ValidPassword123!');
    await expect(page).toHaveURL(/\/app\/scenario-selection/);
    await page.getByRole('link', { name: /my content/i }).click();

    // Personalities CRUD
    await page.getByRole('link', { name: /my personalities/i }).click();
    await expect(page).toHaveURL(/\/app\/my-content\/personalities$/);
    await page.getByRole('button', { name: /create new personality/i }).click();
    const personalityForm = page.locator('form.create-form');
    await personalityForm.getByLabel('Name').fill('Playful');
    await personalityForm
      .getByLabel('Personality Description')
      .fill('Uses humor and everyday examples.');
    await personalityForm.getByRole('button', { name: /create personality/i }).click();
    await expect(page.getByText('Agent personality created successfully')).toBeVisible();

    const pRow = page.locator('.data-table tr').filter({ hasText: 'Playful' });
    await pRow.getByRole('button').filter({ hasText: 'edit' }).click();
    const pDialog = page.getByRole('dialog');
    await pDialog.getByLabel('Name').fill('Playful & Curious');
    await pDialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Agent personality updated successfully')).toBeVisible();

    page.once('dialog', (d) => d.accept());
    await page
      .locator('.data-table tr')
      .filter({ hasText: 'Playful & Curious' })
      .getByRole('button')
      .filter({ hasText: 'delete' })
      .click();
    await expect(page.getByText('Agent personality deleted successfully')).toBeVisible();

    // Agents CRUD
    await page.getByRole('link', { name: /my agents/i }).click();
    await expect(page).toHaveURL(/\/app\/my-content\/agents$/);
    await page.getByRole('button', { name: /create new agent/i }).click();
    const agentForm = page.locator('form.create-form');
    await agentForm.getByLabel('Agent ID').fill('my-agent-sam');
    await agentForm.getByLabel('Name').fill('Sam');
    await agentForm.getByRole('combobox', { name: 'Scenario' }).click();
    await page.getByRole('option', { name: 'My Fractions Task' }).click();
    await agentForm.getByRole('combobox', { name: 'Personality' }).click();
    await page.getByRole('option', { name: 'Eager' }).click();
    await agentForm.getByRole('combobox', { name: 'Voice' }).click();
    await page.getByRole('option', { name: 'Aoede' }).click();
    await agentForm.getByRole('button', { name: /create agent/i }).click();
    await expect(page.getByText('Agent created successfully')).toBeVisible();

    const aRow = page.locator('.data-table tr').filter({ hasText: 'Sam' });
    await aRow.getByRole('button').filter({ hasText: 'edit' }).click();
    const aDialog = page.getByRole('dialog');
    await aDialog.getByLabel('Name').fill('Sam Edited');
    await aDialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Agent updated successfully')).toBeVisible();

    page.once('dialog', (d) => d.accept());
    await page
      .locator('.data-table tr')
      .filter({ hasText: 'Sam Edited' })
      .getByRole('button')
      .filter({ hasText: 'delete' })
      .click();
    await expect(page.getByText('Agent deleted successfully')).toBeVisible();

    // Feedback CRUD
    await page.getByRole('link', { name: /my feedback/i }).click();
    await expect(page).toHaveURL(/\/app\/my-content\/feedback$/);
    await page.getByRole('button', { name: /create new feedback/i }).click();
    const feedbackForm = page.locator('form.create-form');
    await feedbackForm.getByRole('combobox', { name: 'Feedback Type' }).click();
    await page.getByRole('option', { name: 'Summary' }).click();
    await feedbackForm.getByRole('combobox', { name: 'Scenario' }).click();
    await page.getByRole('option', { name: 'My Fractions Task' }).click();
    await feedbackForm.getByLabel('Objective').fill('Reflect on equivalence talk moves.');
    await feedbackForm.getByLabel('Instructions').fill('Provide clear summary bullets.');
    await feedbackForm.getByLabel('Constraints').fill('Be encouraging.');
    await feedbackForm.getByLabel('Context').fill('Fraction lesson rehearsal.');
    await feedbackForm.getByRole('button', { name: /create feedback/i }).click();
    await expect(page.getByText('Feedback created successfully')).toBeVisible();

    const fRow = page
      .locator('.data-table tr')
      .filter({ hasText: 'Reflect on equivalence talk moves.' });
    await fRow.getByRole('button').filter({ hasText: 'edit' }).click();
    const fDialog = page.getByRole('dialog');
    await fDialog.getByLabel('Objective').fill('Reflect on student justifications.');
    await fDialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Feedback updated successfully')).toBeVisible();

    page.once('dialog', (d) => d.accept());
    await page
      .locator('.data-table tr')
      .filter({ hasText: 'Reflect on student justifications.' })
      .getByRole('button')
      .filter({ hasText: 'delete' })
      .click();
    await expect(page.getByText('Feedback deleted successfully')).toBeVisible();
  });
});
