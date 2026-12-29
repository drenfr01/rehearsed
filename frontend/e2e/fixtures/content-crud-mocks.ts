import type { Page, Route } from '@playwright/test';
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
  ScenarioAdminResponse,
  ScenarioCreateRequest,
  ScenarioUpdateRequest,
  ScenarioWithOwnerResponse,
} from '../../src/app/core/api';
import {
  applyDefinedFields,
  fulfillJson,
  makeAgent,
  makeFeedback,
  makePersonality,
  makeScenarioAdmin,
} from './api-mocks';

export interface RecordedRequest {
  method: string;
  path: string;
  body: unknown;
}

export interface PlannedApiError {
  method?: string;
  path?: string;
  status: number;
  detail: string;
}

export interface ContentCrudStore {
  scenarios: ScenarioAdminResponse[];
  allScenarios?: ScenarioWithOwnerResponse[];
  personalities: AgentPersonalityResponse[];
  agents: AgentResponse[];
  feedbacks: FeedbackResponse[];
  nextScenarioId: number;
  nextPersonalityId: number;
  nextFeedbackId: number;
  recordedRequests: RecordedRequest[];
  nextError: PlannedApiError | null;
}

export interface ContentOwnership {
  ownerId: number | null;
  isGlobal: boolean;
}

export function consumePlannedError(
  store: { nextError: PlannedApiError | null },
  method: string,
  path: string,
): PlannedApiError | null {
  const err = store.nextError;
  if (!err) return null;
  if (err.method && err.method !== method) return null;
  if (err.path && err.path !== path) return null;
  store.nextError = null;
  return err;
}

function removeById<T extends { id: string | number }>(list: T[], id: string | number): boolean {
  const index = list.findIndex((item) => item.id === id);
  if (index === -1) return false;
  list.splice(index, 1);
  return true;
}

function recordMutation(
  store: ContentCrudStore,
  method: string,
  path: string,
  route: Route,
): unknown {
  if (method === 'GET') return undefined;
  const rawBody = route.request().postData();
  const body: unknown = rawBody ? (route.request().postDataJSON() as unknown) : undefined;
  store.recordedRequests.push({ method, path, body });
  return body;
}

async function handleScenarioRoutes(
  route: Route,
  method: string,
  path: string,
  store: ContentCrudStore,
  ownership: ContentOwnership,
): Promise<boolean> {
  if (path === '/scenarios' && method === 'GET') {
    await fulfillJson(route, store.scenarios);
    return true;
  }
  if (path === '/scenarios' && method === 'POST') {
    const body = route.request().postDataJSON() as ScenarioCreateRequest;
    const created = makeScenarioAdmin({
      ...body,
      id: store.nextScenarioId++,
      owner_id: ownership.ownerId,
      is_global: ownership.isGlobal,
    });
    store.scenarios.push(created);
    store.allScenarios?.push(created);
    await fulfillJson(route, created, 201);
    return true;
  }
  const match = path.match(/^\/scenarios\/(\d+)$/);
  if (!match) return false;

  const id = Number(match[1]);
  if (method === 'PUT') {
    const scenario = store.scenarios.find((s) => s.id === id);
    if (!scenario) {
      await fulfillJson(route, { detail: `Scenario ${id} not found` }, 404);
      return true;
    }
    const body = route.request().postDataJSON() as ScenarioUpdateRequest;
    applyDefinedFields(scenario, body);
    const mirrored = store.allScenarios?.find((s) => s.id === id);
    if (mirrored) applyDefinedFields(mirrored, body);
    await fulfillJson(route, scenario);
    return true;
  }
  if (method === 'DELETE') {
    if (!removeById(store.scenarios, id)) {
      await fulfillJson(route, { detail: `Scenario ${id} not found` }, 404);
      return true;
    }
    if (store.allScenarios) removeById(store.allScenarios, id);
    const res: DeleteScenarioResponse = { message: 'Scenario deleted' };
    await fulfillJson(route, res);
    return true;
  }
  return false;
}

async function handlePersonalityRoutes(
  route: Route,
  method: string,
  path: string,
  store: ContentCrudStore,
  ownership: ContentOwnership,
): Promise<boolean> {
  if (path === '/agent-personalities' && method === 'GET') {
    await fulfillJson(route, store.personalities);
    return true;
  }
  if (path === '/agent-personalities' && method === 'POST') {
    const body = route.request().postDataJSON() as AgentPersonalityCreate;
    const created = makePersonality({
      ...body,
      id: store.nextPersonalityId++,
      owner_id: ownership.ownerId,
      is_global: ownership.isGlobal,
    });
    store.personalities.push(created);
    await fulfillJson(route, created, 201);
    return true;
  }
  const match = path.match(/^\/agent-personalities\/(\d+)$/);
  if (!match) return false;

  const id = Number(match[1]);
  if (method === 'PUT') {
    const personality = store.personalities.find((p) => p.id === id);
    if (!personality) {
      await fulfillJson(route, { detail: `Personality ${id} not found` }, 404);
      return true;
    }
    const body = route.request().postDataJSON() as AgentPersonalityUpdate;
    applyDefinedFields(personality, body);
    await fulfillJson(route, personality);
    return true;
  }
  if (method === 'DELETE') {
    if (!removeById(store.personalities, id)) {
      await fulfillJson(route, { detail: `Personality ${id} not found` }, 404);
      return true;
    }
    const res: DeleteAgentPersonalityResponse = { message: 'Personality deleted' };
    await fulfillJson(route, res);
    return true;
  }
  return false;
}

async function handleAgentRoutes(
  route: Route,
  method: string,
  path: string,
  store: ContentCrudStore,
  ownership: ContentOwnership,
): Promise<boolean> {
  if (path === '/agents' && method === 'GET') {
    await fulfillJson(route, store.agents);
    return true;
  }
  if (path === '/agents' && method === 'POST') {
    const body = route.request().postDataJSON() as AgentCreate;
    const matchedPersonality =
      store.personalities.find((p) => p.id === body.agent_personality_id) ?? store.personalities[0];
    const created = makeAgent({
      ...body,
      agent_personality: matchedPersonality,
      owner_id: ownership.ownerId,
      is_global: ownership.isGlobal,
    });
    store.agents.push(created);
    await fulfillJson(route, created, 201);
    return true;
  }
  const match = path.match(/^\/agents\/([^/]+)$/);
  if (!match) return false;

  const id = decodeURIComponent(match[1]);
  if (method === 'PUT') {
    const agent = store.agents.find((a) => a.id === id);
    if (!agent) {
      await fulfillJson(route, { detail: `Agent ${id} not found` }, 404);
      return true;
    }
    const body = route.request().postDataJSON() as AgentUpdate;
    applyDefinedFields(agent, body);
    const updatedPersonality = store.personalities.find((p) => p.id === agent.agent_personality_id);
    if (updatedPersonality) {
      agent.agent_personality = updatedPersonality;
    }
    await fulfillJson(route, agent);
    return true;
  }
  if (method === 'DELETE') {
    if (!removeById(store.agents, id)) {
      await fulfillJson(route, { detail: `Agent ${id} not found` }, 404);
      return true;
    }
    const res: DeleteAgentResponse = { message: 'Agent deleted' };
    await fulfillJson(route, res);
    return true;
  }
  return false;
}

async function handleFeedbackRoutes(
  route: Route,
  method: string,
  path: string,
  store: ContentCrudStore,
  ownership: ContentOwnership,
): Promise<boolean> {
  if (path === '/feedback' && method === 'GET') {
    await fulfillJson(route, store.feedbacks);
    return true;
  }
  if (path === '/feedback' && method === 'POST') {
    const body = route.request().postDataJSON() as FeedbackCreate;
    const created = makeFeedback({
      ...body,
      output_format: body.output_format ?? '',
      id: store.nextFeedbackId++,
      owner_id: ownership.ownerId,
      is_global: ownership.isGlobal,
    });
    store.feedbacks.push(created);
    await fulfillJson(route, created, 201);
    return true;
  }
  const match = path.match(/^\/feedback\/(\d+)$/);
  if (!match) return false;

  const id = Number(match[1]);
  if (method === 'PUT') {
    const feedback = store.feedbacks.find((f) => f.id === id);
    if (!feedback) {
      await fulfillJson(route, { detail: `Feedback ${id} not found` }, 404);
      return true;
    }
    const body = route.request().postDataJSON() as FeedbackUpdate;
    applyDefinedFields(feedback, body);
    await fulfillJson(route, feedback);
    return true;
  }
  if (method === 'DELETE') {
    if (!removeById(store.feedbacks, id)) {
      await fulfillJson(route, { detail: `Feedback ${id} not found` }, 404);
      return true;
    }
    const res: DeleteFeedbackResponse = { message: 'Feedback deleted' };
    await fulfillJson(route, res);
    return true;
  }
  return false;
}

/**
 * Register shared CRUD routes for scenarios, agent personalities, agents, and feedback
 * under either `/api/v1/admin` or `/api/v1/user-content`.
 * Unmatched paths call `route.fallback()` so specialized routes or the catch-all abort handle them.
 */
export async function registerContentCrudRoutes(
  page: Page,
  apiPrefix: '/api/v1/admin' | '/api/v1/user-content',
  store: ContentCrudStore,
  ownership: ContentOwnership,
): Promise<void> {
  await page.route(`**${apiPrefix}/**`, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.slice(apiPrefix.length);
    const method = route.request().method();

    const isHandledResource =
      path.startsWith('/scenarios') ||
      path.startsWith('/agent-personalities') ||
      path.startsWith('/agents') ||
      path.startsWith('/feedback');

    if (!isHandledResource) {
      await route.fallback();
      return;
    }

    const plannedError = consumePlannedError(store, method, path);
    if (plannedError) {
      recordMutation(store, method, path, route);
      await fulfillJson(route, { detail: plannedError.detail }, plannedError.status);
      return;
    }

    const handlers = [
      handleScenarioRoutes,
      handlePersonalityRoutes,
      handleAgentRoutes,
      handleFeedbackRoutes,
    ];
    for (const handler of handlers) {
      if (await handler(route, method, path, store, ownership)) {
        recordMutation(store, method, path, route);
        return;
      }
    }

    await route.fallback();
  });
}
