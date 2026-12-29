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
  DeleteUserResponse,
  FeedbackCreate,
  FeedbackResponse,
  FeedbackUpdate,
  ScenarioAdminResponse,
  ScenarioCreateRequest,
  ScenarioUpdateRequest,
  UserCreateWritable,
  UserResponse,
} from '../src/app/core/api';
import {
  fulfillJson,
  loginThroughUi,
  makeAgent,
  makeAvatars,
  makeFeedback,
  makePersonality,
  makeScenarioAdmin,
  makeUser,
  makeVoices,
  mockAuthRoutes,
} from './fixtures/api-mocks';

interface AdminStore {
  users: UserResponse[];
  pendingUsers: UserResponse[];
  scenarios: ScenarioAdminResponse[];
  personalities: AgentPersonalityResponse[];
  agents: AgentResponse[];
  feedbacks: FeedbackResponse[];
  nextUserId: number;
  nextScenarioId: number;
  nextPersonalityId: number;
  nextFeedbackId: number;
  lastUserUpdateQuery: string;
}

function createInitialStore(): AdminStore {
  return {
    users: [makeUser({ id: 1, email: 'admin@example.com', is_admin: true, is_approved: true })],
    pendingUsers: [
      makeUser({ id: 10, email: 'alice.pending@example.com', is_admin: false, is_approved: false }),
      makeUser({ id: 11, email: 'bob.pending@example.com', is_admin: false, is_approved: false }),
    ],
    scenarios: [makeScenarioAdmin()],
    personalities: [makePersonality()],
    agents: [makeAgent()],
    feedbacks: [makeFeedback()],
    nextUserId: 20,
    nextScenarioId: 2,
    nextPersonalityId: 2,
    nextFeedbackId: 2,
    lastUserUpdateQuery: '',
  };
}

async function setupAdminMocks(page: Page, store: AdminStore): Promise<void> {
  const voices = makeVoices();
  const avatars = makeAvatars();

  await mockAuthRoutes(page, { isAdmin: true, scenarios: store.scenarios, agents: store.agents });

  await page.route('**/api/v1/user-content/agent-voices', async (route) => {
    await fulfillJson(route, voices);
  });

  await page.route('**/api/v1/avatars', async (route) => {
    await fulfillJson(route, avatars);
  });

  await page.route('**/api/v1/admin/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.replace(/^\/api\/v1\/admin/, '');
    const method = req.method();

    // Users
    if (path === '/users/pending' && method === 'GET') {
      await fulfillJson(route, store.pendingUsers);
      return;
    }
    if (path === '/users' && method === 'GET') {
      await fulfillJson(route, store.users);
      return;
    }
    if (path === '/users' && method === 'POST') {
      const body = req.postDataJSON() as UserCreateWritable;
      const created = makeUser({
        id: store.nextUserId++,
        email: body.email,
        is_admin: false,
        is_approved: true,
      });
      store.users.push(created);
      await fulfillJson(route, created, 201);
      return;
    }
    const approveMatch = path.match(/^\/users\/(\d+)\/approve$/);
    if (approveMatch && method === 'POST') {
      const id = Number(approveMatch[1]);
      const idx = store.pendingUsers.findIndex((u) => u.id === id);
      const user = store.pendingUsers.splice(idx, 1)[0];
      const approved: UserResponse = { ...user, is_approved: true };
      store.users.push(approved);
      await fulfillJson(route, approved);
      return;
    }
    const rejectMatch = path.match(/^\/users\/(\d+)\/reject$/);
    if (rejectMatch && method === 'POST') {
      const id = Number(rejectMatch[1]);
      store.pendingUsers = store.pendingUsers.filter((u) => u.id !== id);
      const res: DeleteUserResponse = { message: 'User rejected' };
      await fulfillJson(route, res);
      return;
    }
    const userMatch = path.match(/^\/users\/(\d+)$/);
    if (userMatch && method === 'PUT') {
      const id = Number(userMatch[1]);
      store.lastUserUpdateQuery = url.search;
      const email = url.searchParams.get('email');
      const isAdminParam = url.searchParams.get('is_admin');
      const user = store.users.find((u) => u.id === id)!;
      if (email !== null) user.email = email;
      if (isAdminParam !== null) user.is_admin = isAdminParam === 'true';
      await fulfillJson(route, user);
      return;
    }
    if (userMatch && method === 'DELETE') {
      const id = Number(userMatch[1]);
      store.users = store.users.filter((u) => u.id !== id);
      const res: DeleteUserResponse = { message: 'User deleted' };
      await fulfillJson(route, res);
      return;
    }

    // Scenarios
    if (path === '/scenarios' && method === 'GET') {
      await fulfillJson(route, store.scenarios);
      return;
    }
    if (path === '/scenarios' && method === 'POST') {
      const body = req.postDataJSON() as ScenarioCreateRequest;
      const created = makeScenarioAdmin({ ...body, id: store.nextScenarioId++ });
      store.scenarios.push(created);
      await fulfillJson(route, created, 201);
      return;
    }
    const scenarioMatch = path.match(/^\/scenarios\/(\d+)$/);
    if (scenarioMatch && method === 'PUT') {
      const id = Number(scenarioMatch[1]);
      const body = req.postDataJSON() as ScenarioUpdateRequest;
      const scenario = store.scenarios.find((s) => s.id === id)!;
      Object.assign(
        scenario,
        Object.fromEntries(Object.entries(body).filter(([, v]) => v !== null && v !== undefined)),
      );
      await fulfillJson(route, scenario);
      return;
    }
    if (scenarioMatch && method === 'DELETE') {
      const id = Number(scenarioMatch[1]);
      store.scenarios = store.scenarios.filter((s) => s.id !== id);
      const res: DeleteScenarioResponse = { message: 'Scenario deleted' };
      await fulfillJson(route, res);
      return;
    }

    // Personalities
    if (path === '/agent-personalities' && method === 'GET') {
      await fulfillJson(route, store.personalities);
      return;
    }
    if (path === '/agent-personalities' && method === 'POST') {
      const body = req.postDataJSON() as AgentPersonalityCreate;
      const created = makePersonality({ ...body, id: store.nextPersonalityId++ });
      store.personalities.push(created);
      await fulfillJson(route, created, 201);
      return;
    }
    const personalityMatch = path.match(/^\/agent-personalities\/(\d+)$/);
    if (personalityMatch && method === 'PUT') {
      const id = Number(personalityMatch[1]);
      const body = req.postDataJSON() as AgentPersonalityUpdate;
      const personality = store.personalities.find((p) => p.id === id)!;
      if (body.name) personality.name = body.name;
      if (body.personality_description) {
        personality.personality_description = body.personality_description;
      }
      await fulfillJson(route, personality);
      return;
    }
    if (personalityMatch && method === 'DELETE') {
      const id = Number(personalityMatch[1]);
      store.personalities = store.personalities.filter((p) => p.id !== id);
      const res: DeleteAgentPersonalityResponse = { message: 'Personality deleted' };
      await fulfillJson(route, res);
      return;
    }

    // Agents
    if (path === '/agents' && method === 'GET') {
      await fulfillJson(route, store.agents);
      return;
    }
    if (path === '/agents' && method === 'POST') {
      const body = req.postDataJSON() as AgentCreate;
      const created = makeAgent({ ...body });
      store.agents.push(created);
      await fulfillJson(route, created, 201);
      return;
    }
    const agentMatch = path.match(/^\/agents\/([^/]+)$/);
    if (agentMatch && method === 'PUT') {
      const id = decodeURIComponent(agentMatch[1]);
      const body = req.postDataJSON() as AgentUpdate;
      const agent = store.agents.find((a) => a.id === id)!;
      Object.assign(
        agent,
        Object.fromEntries(Object.entries(body).filter(([, v]) => v !== null && v !== undefined)),
      );
      await fulfillJson(route, agent);
      return;
    }
    if (agentMatch && method === 'DELETE') {
      const id = decodeURIComponent(agentMatch[1]);
      store.agents = store.agents.filter((a) => a.id !== id);
      const res: DeleteAgentResponse = { message: 'Agent deleted' };
      await fulfillJson(route, res);
      return;
    }

    // Feedback
    if (path === '/feedback' && method === 'GET') {
      await fulfillJson(route, store.feedbacks);
      return;
    }
    if (path === '/feedback' && method === 'POST') {
      const body = req.postDataJSON() as FeedbackCreate;
      const created = makeFeedback({
        ...body,
        output_format: body.output_format ?? '',
        id: store.nextFeedbackId++,
      });
      store.feedbacks.push(created);
      await fulfillJson(route, created, 201);
      return;
    }
    const feedbackMatch = path.match(/^\/feedback\/(\d+)$/);
    if (feedbackMatch && method === 'PUT') {
      const id = Number(feedbackMatch[1]);
      const body = req.postDataJSON() as FeedbackUpdate;
      const feedback = store.feedbacks.find((f) => f.id === id)!;
      Object.assign(
        feedback,
        Object.fromEntries(Object.entries(body).filter(([, v]) => v !== null && v !== undefined)),
      );
      await fulfillJson(route, feedback);
      return;
    }
    if (feedbackMatch && method === 'DELETE') {
      const id = Number(feedbackMatch[1]);
      store.feedbacks = store.feedbacks.filter((f) => f.id !== id);
      const res: DeleteFeedbackResponse = { message: 'Feedback deleted' };
      await fulfillJson(route, res);
      return;
    }

    await route.abort();
  });
}

test.describe('Admin User Approval & CRUD Dialogs', () => {
  test('approves and rejects pending users, creates, edits via dialog, and deletes users', async ({
    page,
  }) => {
    const store = createInitialStore();
    await setupAdminMocks(page, store);

    await loginThroughUi(page, 'admin@example.com', 'AdminPassword123!');
    await expect(page).toHaveURL(/\/app\/scenario-selection/);

    await page.getByRole('link', { name: /admin dashboard/i }).click();
    await expect(page).toHaveURL(/\/app\/admin$/);

    // Approve Alice
    const pendingCard = page.locator('.pending-card');
    await expect(pendingCard).toBeVisible();
    await pendingCard
      .locator('tr')
      .filter({ hasText: 'alice.pending@example.com' })
      .getByRole('button', { name: /approve/i })
      .click();

    await expect(
      page.getByText('User alice.pending@example.com approved successfully'),
    ).toBeVisible();
    await expect(
      page.locator('.users-table tr').filter({ hasText: 'alice.pending@example.com' }),
    ).toContainText('Approved');

    // Reject Bob
    page.once('dialog', (dialog) => dialog.accept());
    await pendingCard
      .locator('tr')
      .filter({ hasText: 'bob.pending@example.com' })
      .getByRole('button', { name: /reject/i })
      .click();

    await expect(page.getByText('User bob.pending@example.com rejected and deleted')).toBeVisible();
    await expect(pendingCard).toBeHidden();

    // Create new user
    await page.getByRole('button', { name: /create new user/i }).click();
    const createForm = page.locator('form.create-form');
    await createForm.getByLabel('Email').fill('charlie@example.com');
    await createForm.getByLabel('Password').fill('CharliePass1!');
    await createForm.getByRole('button', { name: /create user/i }).click();

    await expect(page.getByText('User created successfully')).toBeVisible();
    const charlieRow = page.locator('.users-table tr').filter({ hasText: 'charlie@example.com' });
    await expect(charlieRow).toBeVisible();

    // Edit user via EditUserDialog (assert query params)
    await charlieRow.getByRole('button').filter({ hasText: 'edit' }).click();
    const dialog = page.getByRole('dialog');
    await expect(dialog).toBeVisible();
    await dialog.getByLabel('Email').fill('charlie.admin@example.com');
    await dialog.getByRole('switch', { name: /administrator/i }).click();
    await dialog.getByRole('button', { name: /save changes/i }).click();

    await expect(page.getByText('User updated successfully')).toBeVisible();
    const updateParams = new URLSearchParams(store.lastUserUpdateQuery);
    expect(updateParams.get('email')).toBe('charlie.admin@example.com');
    expect(updateParams.get('is_admin')).toBe('true');
    const updatedRow = page
      .locator('.users-table tr')
      .filter({ hasText: 'charlie.admin@example.com' });
    await expect(updatedRow).toContainText('admin_panel_settings');

    // Delete user
    page.once('dialog', (d) => d.accept());
    await updatedRow.getByRole('button').filter({ hasText: 'delete' }).click();
    await expect(page.getByText('User deleted successfully')).toBeVisible();
    await expect(updatedRow).toHaveCount(0);
  });

  test('manages scenarios, personalities, agents, and feedback via admin CRUD dialogs', async ({
    page,
  }) => {
    const store = createInitialStore();
    await setupAdminMocks(page, store);

    await loginThroughUi(page, 'admin@example.com', 'AdminPassword123!');
    await expect(page).toHaveURL(/\/app\/scenario-selection/);
    await page.getByRole('link', { name: /admin dashboard/i }).click();

    // Scenarios CRUD
    await page.getByRole('link', { name: /scenarios/i }).click();
    await expect(page).toHaveURL(/\/app\/admin\/scenarios$/);
    await page.getByRole('button', { name: /create new scenario/i }).click();
    const scenarioForm = page.locator('form.create-form');
    await scenarioForm.getByLabel('Name').fill('Linear Systems');
    await scenarioForm
      .getByLabel('Description')
      .fill('Compare substitution and elimination methods.');
    await scenarioForm
      .getByLabel('Overview')
      .fill('Practice pressing students on equivalent equations.');
    await scenarioForm
      .getByLabel('System Instructions')
      .fill('Simulate an 8th-grade algebra classroom.');
    await scenarioForm.getByLabel('Initial Prompt').fill('How can we solve this system?');
    await scenarioForm.getByLabel('Teaching Objectives').fill('Surface algebraic misconceptions.');
    await scenarioForm.getByRole('button', { name: /create scenario/i }).click();
    await expect(page.getByText('Scenario created successfully')).toBeVisible();

    const scenarioRow = page.locator('.scenarios-table tr').filter({ hasText: 'Linear Systems' });
    await scenarioRow.getByRole('button').filter({ hasText: 'edit' }).click();
    const scenarioDialog = page.getByRole('dialog');
    await scenarioDialog.getByLabel('Name').fill('Linear Systems v2');
    await scenarioDialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Scenario updated successfully')).toBeVisible();
    await expect(
      page.locator('.scenarios-table tr').filter({ hasText: 'Linear Systems v2' }),
    ).toBeVisible();

    page.once('dialog', (d) => d.accept());
    await page
      .locator('.scenarios-table tr')
      .filter({ hasText: 'Linear Systems v2' })
      .getByRole('button')
      .filter({ hasText: 'delete' })
      .click();
    await expect(page.getByText('Scenario deleted successfully')).toBeVisible();

    // Personalities CRUD
    await page.getByRole('link', { name: /personalities/i }).click();
    await expect(page).toHaveURL(/\/app\/admin\/agent-personalities$/);
    await page.getByRole('button', { name: /create new personality/i }).click();
    const personalityForm = page.locator('form.create-form');
    await personalityForm.getByLabel('Name').fill('Reflective');
    await personalityForm
      .getByLabel('Personality Description')
      .fill('Thinks carefully before responding to peers.');
    await personalityForm.getByRole('button', { name: /create personality/i }).click();
    await expect(page.getByText('Agent personality created successfully')).toBeVisible();

    const personalityRow = page
      .locator('.personalities-table tr')
      .filter({ hasText: 'Reflective' });
    await personalityRow.getByRole('button').filter({ hasText: 'edit' }).click();
    const personalityDialog = page.getByRole('dialog');
    await personalityDialog.getByLabel('Name').fill('Reflective Thinker');
    await personalityDialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Agent personality updated successfully')).toBeVisible();

    page.once('dialog', (d) => d.accept());
    await page
      .locator('.personalities-table tr')
      .filter({ hasText: 'Reflective Thinker' })
      .getByRole('button')
      .filter({ hasText: 'delete' })
      .click();
    await expect(page.getByText('Agent personality deleted successfully')).toBeVisible();

    // Agents CRUD
    await page.getByRole('link', { name: /agents/i }).click();
    await expect(page).toHaveURL(/\/app\/admin\/agents$/);
    await page.getByRole('button', { name: /create new agent/i }).click();
    const agentForm = page.locator('form.create-form');
    await agentForm.getByLabel('Agent ID').fill('agent-leo');
    await agentForm.getByLabel('Name').fill('Leo');
    await agentForm.getByRole('combobox', { name: 'Scenario' }).click();
    await page.getByRole('option', { name: 'Fish Tank' }).click();
    await agentForm.getByRole('combobox', { name: 'Personality' }).click();
    await page.getByRole('option', { name: 'Curious' }).click();
    await agentForm.getByRole('combobox', { name: 'Voice' }).click();
    await page.getByRole('option', { name: 'Puck' }).click();
    await agentForm.getByRole('combobox', { name: 'Avatar' }).click();
    await page.getByRole('option', { name: 'Student 1' }).click();
    await agentForm.getByRole('button', { name: /create agent/i }).click();
    await expect(page.getByText('Agent created successfully')).toBeVisible();

    const agentRow = page.locator('.agents-table tr').filter({ hasText: 'Leo' });
    await agentRow.getByRole('button').filter({ hasText: 'edit' }).click();
    const agentDialog = page.getByRole('dialog');
    await agentDialog.getByLabel('Name').fill('Leo Updated');
    await agentDialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Agent updated successfully')).toBeVisible();

    page.once('dialog', (d) => d.accept());
    await page
      .locator('.agents-table tr')
      .filter({ hasText: 'Leo Updated' })
      .getByRole('button')
      .filter({ hasText: 'delete' })
      .click();
    await expect(page.getByText('Agent deleted successfully')).toBeVisible();

    // Feedback CRUD
    await page.getByRole('link', { name: /^feedback$/i }).click();
    await expect(page).toHaveURL(/\/app\/admin\/feedback$/);
    await page.getByRole('button', { name: /create new feedback/i }).click();
    const feedbackForm = page.locator('form.create-form');
    await feedbackForm.getByRole('combobox', { name: 'Feedback Type' }).click();
    await page.getByRole('option', { name: 'Summary' }).click();
    await feedbackForm.getByRole('combobox', { name: 'Scenario' }).click();
    await page.getByRole('option', { name: 'Fish Tank' }).click();
    await feedbackForm.getByLabel('Objective').fill('Summarize teacher questioning moves.');
    await feedbackForm.getByLabel('Instructions').fill('Highlight key moments.');
    await feedbackForm.getByLabel('Constraints').fill('Stay constructive.');
    await feedbackForm.getByLabel('Context').fill('Grade 3 rehearsal.');
    await feedbackForm.getByRole('button', { name: /create feedback/i }).click();
    await expect(page.getByText('Feedback created successfully')).toBeVisible();

    const feedbackRow = page
      .locator('.feedback-table tr')
      .filter({ hasText: 'Summarize teacher questioning moves.' });
    await feedbackRow.getByRole('button').filter({ hasText: 'edit' }).click();
    const feedbackDialog = page.getByRole('dialog');
    await feedbackDialog.getByLabel('Objective').fill('Summarize key discourse moves.');
    await feedbackDialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Feedback updated successfully')).toBeVisible();

    page.once('dialog', (d) => d.accept());
    await page
      .locator('.feedback-table tr')
      .filter({ hasText: 'Summarize key discourse moves.' })
      .getByRole('button')
      .filter({ hasText: 'delete' })
      .click();
    await expect(page.getByText('Feedback deleted successfully')).toBeVisible();
  });
});
