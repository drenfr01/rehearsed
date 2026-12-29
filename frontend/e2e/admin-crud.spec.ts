import { expect, Page, test } from '@playwright/test';
import type { DeleteUserResponse, UserCreateWritable, UserResponse } from '../src/app/core/api';
import {
  fulfillJson,
  makeAgent,
  makeAvatars,
  makeFeedback,
  makePersonality,
  makeScenarioAdmin,
  makeUser,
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

interface AdminStore extends ContentCrudStore {
  users: UserResponse[];
  pendingUsers: UserResponse[];
  nextUserId: number;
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
    recordedRequests: [],
    nextError: null,
  };
}

async function registerAdminUserRoutes(page: Page, store: AdminStore): Promise<void> {
  await page.route('**/api/v1/admin/users**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.replace(/^\/api\/v1\/admin/, '');
    const method = req.method();

    const plannedError = consumePlannedError(store, method, path);
    if (plannedError) {
      store.recordedRequests.push({
        method,
        path,
        body: req.postData() ? req.postDataJSON() : undefined,
      });
      await fulfillJson(route, { detail: plannedError.detail }, plannedError.status);
      return;
    }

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
      store.recordedRequests.push({ method, path, body });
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
      if (idx === -1) {
        await fulfillJson(route, { detail: `Pending user ${id} not found` }, 404);
        return;
      }
      const [user] = store.pendingUsers.splice(idx, 1);
      const approved: UserResponse = { ...user, is_approved: true };
      store.users.push(approved);
      await fulfillJson(route, approved);
      return;
    }

    const rejectMatch = path.match(/^\/users\/(\d+)\/reject$/);
    if (rejectMatch && method === 'POST') {
      const id = Number(rejectMatch[1]);
      const idx = store.pendingUsers.findIndex((u) => u.id === id);
      if (idx === -1) {
        await fulfillJson(route, { detail: `Pending user ${id} not found` }, 404);
        return;
      }
      store.pendingUsers.splice(idx, 1);
      store.recordedRequests.push({ method, path, body: undefined });
      const res: DeleteUserResponse = { message: 'User rejected' };
      await fulfillJson(route, res);
      return;
    }

    const userMatch = path.match(/^\/users\/(\d+)$/);
    if (userMatch && method === 'PUT') {
      const id = Number(userMatch[1]);
      const user = store.users.find((u) => u.id === id);
      if (!user) {
        await fulfillJson(route, { detail: `User ${id} not found` }, 404);
        return;
      }
      store.lastUserUpdateQuery = url.search;
      store.recordedRequests.push({ method, path, body: Object.fromEntries(url.searchParams) });
      const email = url.searchParams.get('email');
      const isAdminParam = url.searchParams.get('is_admin');
      if (email !== null) user.email = email;
      if (isAdminParam !== null) user.is_admin = isAdminParam === 'true';
      await fulfillJson(route, user);
      return;
    }

    if (userMatch && method === 'DELETE') {
      const id = Number(userMatch[1]);
      const idx = store.users.findIndex((u) => u.id === id);
      if (idx === -1) {
        await fulfillJson(route, { detail: `User ${id} not found` }, 404);
        return;
      }
      store.users.splice(idx, 1);
      store.recordedRequests.push({ method, path, body: undefined });
      const res: DeleteUserResponse = { message: 'User deleted' };
      await fulfillJson(route, res);
      return;
    }

    await route.fallback();
  });
}

async function setupAdminMocks(page: Page, store: AdminStore): Promise<void> {
  const voices = makeVoices();
  const avatars = makeAvatars();

  await seedAuthSession(page, true);
  // Register catch-all abort via mockAuthRoutes first, then CRUD routes, then specialized user routes.
  await mockAuthRoutes(page, {
    isAdmin: true,
    scenarios: () => store.scenarios,
    agents: () => store.agents,
  });

  await page.route('**/api/v1/user-content/agent-voices', async (route) => {
    await fulfillJson(route, voices);
  });
  await page.route('**/api/v1/avatars', async (route) => {
    await fulfillJson(route, avatars);
  });

  await registerContentCrudRoutes(page, '/api/v1/admin', store, {
    ownerId: null,
    isGlobal: true,
  });
  await registerAdminUserRoutes(page, store);
}

test.describe('Admin User Approval & CRUD Dialogs', () => {
  test('approves/rejects pending users, validates EditUserDialog, handles errors, and deletes users', async ({
    page,
  }) => {
    const store = createInitialStore();
    await setupAdminMocks(page, store);

    await page.goto('/app/admin');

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

    // Dismiss reject confirmation for Bob -> row remains and no reject request fired
    const bobRow = pendingCard.locator('tr').filter({ hasText: 'bob.pending@example.com' });
    page.once('dialog', (dialog) => dialog.dismiss());
    await bobRow.getByRole('button', { name: /reject/i }).click();
    await expect(bobRow).toBeVisible();
    expect(store.recordedRequests.some((r) => r.path === '/users/11/reject')).toBe(false);

    // Accept reject for Bob -> pending card hides
    page.once('dialog', (dialog) => dialog.accept());
    await bobRow.getByRole('button', { name: /reject/i }).click();
    await expect(page.getByText('User bob.pending@example.com rejected and deleted')).toBeVisible();
    await expect(pendingCard).toBeHidden();

    // Surface 400 error on duplicate user create without corrupting table
    store.nextError = {
      method: 'POST',
      path: '/users',
      status: 400,
      detail: 'Email already exists',
    };
    await page.getByRole('button', { name: /create new user/i }).click();
    const createForm = page.locator('form.create-form');
    await createForm.getByLabel('Email').fill('admin@example.com');
    await createForm.getByLabel('Password').fill('CharliePass1!');
    await createForm.getByRole('button', { name: /create user/i }).click();
    await expect(page.getByText('Email already exists')).toBeVisible();
    await expect(page.locator('.users-table tbody tr')).toHaveCount(2);

    // Create Charlie successfully
    await createForm.getByLabel('Email').fill('charlie@example.com');
    await createForm.getByRole('button', { name: /create user/i }).click();
    await expect(page.getByText('User created successfully')).toBeVisible();
    const charlieRow = page.locator('.users-table tr').filter({ hasText: 'charlie@example.com' });
    await expect(charlieRow).toBeVisible();

    // EditUserDialog validation + Cancel sends no PUT
    let dialog = await openRowEditDialog(page, charlieRow);
    await dialog.getByLabel('Email').fill('not-an-email');
    await dialog.getByLabel('Email').blur();
    await expect(dialog.getByRole('button', { name: /save changes/i })).toBeDisabled();
    await dialog.getByRole('button', { name: /cancel/i }).click();
    await expect(dialog).toBeHidden();
    expect(store.recordedRequests.some((r) => r.method === 'PUT')).toBe(false);

    // EditUserDialog save asserts query params
    dialog = await openRowEditDialog(page, charlieRow);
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

    // Delete user and verify row removed
    await deleteRow(page, updatedRow);
    await expect(page.getByText('User deleted successfully')).toBeVisible();
    await expect(updatedRow).toHaveCount(0);
  });

  test('manages scenarios CRUD and asserts request payloads and row removal', async ({ page }) => {
    const store = createInitialStore();
    await setupAdminMocks(page, store);

    await page.goto('/app/admin/scenarios');

    await page.getByRole('button', { name: /create new scenario/i }).click();
    const form = page.locator('form.create-form');
    await form.getByLabel('Name').fill('Linear Systems');
    await form.getByLabel('Description').fill('Compare substitution and elimination methods.');
    await form.getByLabel('Overview').fill('Practice pressing students on equivalent equations.');
    await form.getByLabel('System Instructions').fill('Simulate an 8th-grade algebra classroom.');
    await form.getByLabel('Initial Prompt').fill('How can we solve this system?');
    await form.getByLabel('Teaching Objectives').fill('Surface algebraic misconceptions.');
    await form.getByRole('button', { name: /create scenario/i }).click();

    await expect(page.getByText('Scenario created successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toEqual({
      method: 'POST',
      path: '/scenarios',
      body: {
        name: 'Linear Systems',
        description: 'Compare substitution and elimination methods.',
        overview: 'Practice pressing students on equivalent equations.',
        system_instructions: 'Simulate an 8th-grade algebra classroom.',
        initial_prompt: 'How can we solve this system?',
        teaching_objectives: 'Surface algebraic misconceptions.',
      },
    });

    const row = page.locator('.scenarios-table tr').filter({ hasText: 'Linear Systems' });
    let dialog = await openRowEditDialog(page, row);
    await dialog.getByLabel('Name').fill('Discarded Edit');
    await dialog.getByRole('button', { name: /cancel/i }).click();
    expect(store.recordedRequests.some((r) => r.method === 'PUT')).toBe(false);

    dialog = await openRowEditDialog(page, row);
    await dialog.getByLabel('Name').fill('Linear Systems v2');
    await dialog.getByRole('button', { name: /save changes/i }).click();
    await expect(page.getByText('Scenario updated successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'PUT',
      path: '/scenarios/2',
      body: { name: 'Linear Systems v2' },
    });

    const updatedRow = page.locator('.scenarios-table tr').filter({ hasText: 'Linear Systems v2' });
    await expect(updatedRow).toBeVisible();

    await deleteRow(page, updatedRow);
    await expect(page.getByText('Scenario deleted successfully')).toBeVisible();
    await expect(updatedRow).toHaveCount(0);
  });

  test('manages personalities CRUD and asserts request payloads and row removal', async ({
    page,
  }) => {
    const store = createInitialStore();
    await setupAdminMocks(page, store);

    await page.goto('/app/admin/agent-personalities');

    await page.getByRole('button', { name: /create new personality/i }).click();
    const form = page.locator('form.create-form');
    await form.getByLabel('Name').fill('Reflective');
    await form
      .getByLabel('Personality Description')
      .fill('Thinks carefully before responding to peers.');
    await form.getByRole('button', { name: /create personality/i }).click();

    await expect(page.getByText('Agent personality created successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toEqual({
      method: 'POST',
      path: '/agent-personalities',
      body: {
        name: 'Reflective',
        personality_description: 'Thinks carefully before responding to peers.',
      },
    });

    const row = page.locator('.personalities-table tr').filter({ hasText: 'Reflective' });
    const dialog = await openRowEditDialog(page, row);
    await dialog.getByLabel('Name').fill('Reflective Thinker');
    await dialog.getByRole('button', { name: /save changes/i }).click();

    await expect(page.getByText('Agent personality updated successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'PUT',
      path: '/agent-personalities/2',
      body: { name: 'Reflective Thinker' },
    });

    const updatedRow = page
      .locator('.personalities-table tr')
      .filter({ hasText: 'Reflective Thinker' });
    await expect(updatedRow).toBeVisible();

    await deleteRow(page, updatedRow);
    await expect(page.getByText('Agent personality deleted successfully')).toBeVisible();
    await expect(updatedRow).toHaveCount(0);
  });

  test('manages agents CRUD and asserts selected scenario, personality, voice, and avatar payloads', async ({
    page,
  }) => {
    const store = createInitialStore();
    await setupAdminMocks(page, store);

    await page.goto('/app/admin/agents');

    await page.getByRole('button', { name: /create new agent/i }).click();
    const form = page.locator('form.create-form');
    await form.getByLabel('Agent ID').fill('agent-leo');
    await form.getByLabel('Name').fill('Leo');
    await selectMatOption(page, form, 'Scenario', 'Fish Tank');
    await selectMatOption(page, form, 'Personality', 'Curious');
    await selectMatOption(page, form, 'Voice', 'Puck');
    await selectMatOption(page, form, 'Avatar', 'Student 1');
    await form.getByRole('button', { name: /create agent/i }).click();

    await expect(page.getByText('Agent created successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'POST',
      path: '/agents',
      body: {
        id: 'agent-leo',
        name: 'Leo',
        scenario_id: 1,
        agent_personality_id: 1,
        voice: 'Puck',
        avatar_gcs_uri: 'avatars/student-1.png',
      },
    });

    const row = page.locator('.agents-table tr').filter({ hasText: 'Leo' });
    const dialog = await openRowEditDialog(page, row);
    await dialog.getByLabel('Name').fill('Leo Updated');
    await dialog.getByRole('button', { name: /save changes/i }).click();

    await expect(page.getByText('Agent updated successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'PUT',
      path: '/agents/agent-leo',
      body: { name: 'Leo Updated', voice: 'Puck' },
    });

    const updatedRow = page.locator('.agents-table tr').filter({ hasText: 'Leo Updated' });
    await expect(updatedRow).toBeVisible();

    await deleteRow(page, updatedRow);
    await expect(page.getByText('Agent deleted successfully')).toBeVisible();
    await expect(updatedRow).toHaveCount(0);
  });

  test('manages feedback CRUD and asserts request payloads and row removal', async ({ page }) => {
    const store = createInitialStore();
    await setupAdminMocks(page, store);

    await page.goto('/app/admin/feedback');

    await page.getByRole('button', { name: /create new feedback/i }).click();
    const form = page.locator('form.create-form');
    await selectMatOption(page, form, 'Feedback Type', 'Summary');
    await selectMatOption(page, form, 'Scenario', 'Fish Tank');
    await form.getByLabel('Objective').fill('Summarize teacher questioning moves.');
    await form.getByLabel('Instructions').fill('Highlight key moments.');
    await form.getByLabel('Constraints').fill('Stay constructive.');
    await form.getByLabel('Context').fill('Grade 3 rehearsal.');
    await form.getByRole('button', { name: /create feedback/i }).click();

    await expect(page.getByText('Feedback created successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'POST',
      path: '/feedback',
      body: {
        feedback_type: 'summary',
        scenario_id: 1,
        objective: 'Summarize teacher questioning moves.',
        instructions: 'Highlight key moments.',
        constraints: 'Stay constructive.',
        context: 'Grade 3 rehearsal.',
      },
    });

    const row = page
      .locator('.feedback-table tr')
      .filter({ hasText: 'Summarize teacher questioning moves.' });
    const dialog = await openRowEditDialog(page, row);
    await dialog.getByLabel('Objective').fill('Summarize key discourse moves.');
    await dialog.getByRole('button', { name: /save changes/i }).click();

    await expect(page.getByText('Feedback updated successfully')).toBeVisible();
    expect(store.recordedRequests.at(-1)).toMatchObject({
      method: 'PUT',
      path: '/feedback/2',
      body: { objective: 'Summarize key discourse moves.' },
    });

    const updatedRow = page
      .locator('.feedback-table tr')
      .filter({ hasText: 'Summarize key discourse moves.' });
    await expect(updatedRow).toBeVisible();

    await deleteRow(page, updatedRow);
    await expect(page.getByText('Feedback deleted successfully')).toBeVisible();
    await expect(updatedRow).toHaveCount(0);
  });
});
