import type { Page, Route } from '@playwright/test';
import type {
  AgentLlmConfigResponse,
  AgentPersonalityResponse,
  AgentResponse,
  AgentType,
  AgentVoiceResponse,
  AvatarResponse,
  FeedbackResponse,
  LlmModelResponse,
  ScenarioAdminResponse,
  ScenarioWithOwnerResponse,
  SessionResponse,
  ThinkingLevel,
  TokenResponse,
  UserResponse,
} from '../../src/app/core/api';

const BASE_TIMESTAMP = '2026-01-01T00:00:00Z';
const FAR_FUTURE_TIMESTAMP = '2099-01-01T00:00:00Z';
const SEEDED_AUTH_FLAG = '__e2e_auth_seeded';

export type MockTokenKind = 'user' | 'session';
export type ResolvableList<T> = T[] | (() => T[]);

function base64UrlEncode(value: string): string {
  return btoa(value).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

/**
 * Build a valid 3-part base64url JWT so AuthService.readAdminFromToken()
 * accurately derives isAdmin() from the payload and tests can distinguish
 * user tokens from session tokens (and rotated session tokens).
 */
export function createMockJwt(
  isAdmin: boolean,
  tokenKind: MockTokenKind = 'session',
  sessionIndex = 1,
): string {
  const header = base64UrlEncode(JSON.stringify({ alg: 'HS256', typ: 'JWT' }));
  const payload = base64UrlEncode(
    JSON.stringify({
      sub: isAdmin ? '1' : '2',
      is_admin: isAdmin,
      token_kind: tokenKind,
      jti: `${tokenKind}-${sessionIndex}`,
    }),
  );
  return `${header}.${payload}.mock-signature`;
}

export async function fulfillJson<T>(route: Route, body: T, status = 200): Promise<void> {
  await route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  });
}

/**
 * Copy only defined, non-null properties from a partial update payload onto target.
 */
export function applyDefinedFields<T extends object>(
  target: T,
  patch: Record<string, unknown>,
): void {
  const definedEntries = Object.entries(patch).filter(
    ([, value]) => value !== null && value !== undefined,
  );
  Object.assign(target, Object.fromEntries(definedEntries));
}

/**
 * Register a catch-all abort for `/api/v1/**` so unmocked requests fail fast
 * instead of silently hitting a locally running backend.
 * Call this before registering specific route handlers (Playwright evaluates LIFO).
 */
export async function blockUnmockedApiRoutes(page: Page): Promise<void> {
  await page.route('**/api/v1/**', async (route) => {
    await route.abort();
  });
}

/**
 * Seed auth session token into localStorage once per browser tab before app bootstrap
 * so non-auth specs can navigate straight to protected routes.
 */
export async function seedAuthSession(page: Page, isAdmin: boolean): Promise<void> {
  const sessionToken = createMockJwt(isAdmin, 'session', 1);
  await page.addInitScript(
    ({ flag, sessionJwt }) => {
      if (sessionStorage.getItem(flag) === 'true') return;
      localStorage.setItem('token', sessionJwt);
      sessionStorage.setItem(flag, 'true');
    },
    { flag: SEEDED_AUTH_FLAG, sessionJwt: sessionToken },
  );
}

export function makeTokenResponse(isAdmin: boolean): TokenResponse {
  return {
    access_token: createMockJwt(isAdmin, 'user'),
    token_type: 'bearer',
    expires_at: FAR_FUTURE_TIMESTAMP,
    is_admin: isAdmin,
  };
}

export function makeSessionResponse(
  isAdmin: boolean,
  sessionId = 'mock-session-1',
  sessionIndex = 1,
): SessionResponse {
  return {
    session_id: sessionId,
    name: 'Test Session',
    token: {
      access_token: createMockJwt(isAdmin, 'session', sessionIndex),
      token_type: 'bearer',
      expires_at: FAR_FUTURE_TIMESTAMP,
    },
  };
}

export function makeScenarioAdmin(
  overrides: Partial<ScenarioAdminResponse> = {},
): ScenarioAdminResponse {
  return {
    id: 1,
    name: 'Fish Tank',
    description: 'Equal groups division discussion.',
    overview: 'Practice eliciting student thinking about equal groups.',
    system_instructions: 'Simulate 3rd-grade math classroom.',
    initial_prompt: 'How many fish go in each tank?',
    teaching_objectives: 'Press students to explain their grouping.',
    created_at: BASE_TIMESTAMP,
    owner_id: null,
    is_global: true,
    ...overrides,
  };
}

export function makeScenario(
  overrides: Partial<ScenarioWithOwnerResponse> = {},
): ScenarioWithOwnerResponse {
  return {
    ...makeScenarioAdmin(),
    ...overrides,
  };
}

export function makePersonality(
  overrides: Partial<AgentPersonalityResponse> = {},
): AgentPersonalityResponse {
  return {
    id: 1,
    name: 'Curious',
    personality_description: 'Eager to share visual grouping ideas.',
    created_at: BASE_TIMESTAMP,
    owner_id: null,
    is_global: true,
    ...overrides,
  };
}

export function makeAgent(overrides: Partial<AgentResponse> = {}): AgentResponse {
  const personality = overrides.agent_personality ?? makePersonality();
  return {
    id: 'agent-maya',
    name: 'Maya',
    scenario_id: 1,
    agent_personality_id: personality.id,
    agent_personality: personality,
    voice: 'Aoede',
    display_text_color: 'teal',
    avatar_gcs_uri: '',
    objective: 'Understand division as equal groups.',
    instructions: 'Respond concisely.',
    constraints: 'Stay in character.',
    context: 'Grade 3 math.',
    created_at: BASE_TIMESTAMP,
    owner_id: null,
    is_global: true,
    ...overrides,
  };
}

export function makeFeedback(overrides: Partial<FeedbackResponse> = {}): FeedbackResponse {
  return {
    id: 1,
    feedback_type: 'inline',
    scenario_id: 1,
    objective: 'Encourage teachers to press for student reasoning.',
    instructions: 'Give brief, actionable coaching after each turn.',
    constraints: 'Keep feedback under two sentences.',
    context: 'Elementary math rehearsal.',
    output_format: '',
    created_at: BASE_TIMESTAMP,
    owner_id: null,
    is_global: true,
    ...overrides,
  };
}

export function makeUser(overrides: Partial<UserResponse> = {}): UserResponse {
  return {
    id: 1,
    email: 'admin@example.com',
    is_admin: true,
    is_approved: true,
    created_at: BASE_TIMESTAMP,
    ...overrides,
  };
}

export function makeVoices(): AgentVoiceResponse[] {
  return [
    { id: 1, voice_name: 'Aoede' },
    { id: 2, voice_name: 'Puck' },
  ];
}

export function makeAvatars(): AvatarResponse[] {
  return [
    { id: 1, name: 'Student 1', file_path: 'avatars/student-1.png' },
    { id: 2, name: 'Student 2', file_path: 'avatars/student-2.png' },
  ];
}

const CLASSROOM_AGENT_TYPES: AgentType[] = [
  'student_agent',
  'student_choice_agent',
  'voice_ingress',
  'inline_feedback',
  'summary_feedback',
];

export function makeLlmModels(): LlmModelResponse[] {
  return [
    {
      id: 1,
      name: 'gemini-helium',
      allowed_thinking_levels: ['minimal', 'low', 'medium', 'high'] satisfies ThinkingLevel[],
      allowed_agent_types: CLASSROOM_AGENT_TYPES,
    },
    {
      id: 2,
      name: 'gemini-4-neon',
      allowed_thinking_levels: ['low', 'medium', 'high'] satisfies ThinkingLevel[],
      allowed_agent_types: CLASSROOM_AGENT_TYPES,
    },
    {
      id: 3,
      name: 'gemini-live-1',
      allowed_thinking_levels: ['minimal', 'low', 'medium', 'high'] satisfies ThinkingLevel[],
      allowed_agent_types: ['gemini_live'],
    },
    {
      id: 4,
      name: 'gemini-3.8-flash-lite-tts',
      allowed_thinking_levels: ['minimal'] satisfies ThinkingLevel[],
      allowed_agent_types: ['tts'],
    },
    {
      id: 5,
      name: 'gemini-3.8-flash-tts',
      allowed_thinking_levels: ['minimal'] satisfies ThinkingLevel[],
      allowed_agent_types: ['tts'],
    },
  ];
}

export function makeDefaultAgentLlmConfigs(): AgentLlmConfigResponse[] {
  const configs: Array<{
    agent_type: AgentType;
    llm_model_id: number;
    llm_model_name: string;
    thinking_level: ThinkingLevel;
  }> = [
    {
      agent_type: 'student_agent',
      llm_model_id: 1,
      llm_model_name: 'gemini-helium',
      thinking_level: 'low',
    },
    {
      agent_type: 'student_choice_agent',
      llm_model_id: 1,
      llm_model_name: 'gemini-helium',
      thinking_level: 'minimal',
    },
    {
      agent_type: 'voice_ingress',
      llm_model_id: 1,
      llm_model_name: 'gemini-helium',
      thinking_level: 'minimal',
    },
    {
      agent_type: 'inline_feedback',
      llm_model_id: 1,
      llm_model_name: 'gemini-helium',
      thinking_level: 'low',
    },
    {
      agent_type: 'summary_feedback',
      llm_model_id: 1,
      llm_model_name: 'gemini-helium',
      thinking_level: 'medium',
    },
    {
      agent_type: 'gemini_live',
      llm_model_id: 3,
      llm_model_name: 'gemini-live-1',
      thinking_level: 'minimal',
    },
    {
      agent_type: 'tts',
      llm_model_id: 4,
      llm_model_name: 'gemini-3.8-flash-lite-tts',
      thinking_level: 'minimal',
    },
  ];
  return configs;
}

export interface MockAuthOptions {
  isAdmin?: boolean;
  scenarios?: ResolvableList<ScenarioWithOwnerResponse>;
  agents?: ResolvableList<AgentResponse>;
  onSessionRequest?: (authHeader: string | undefined) => void;
  onScenariosRequest?: (authHeader: string | undefined) => void;
}

function resolveList<T>(source: ResolvableList<T> | undefined, fallback: () => T[]): T[] {
  if (!source) return fallback();
  return typeof source === 'function' ? source() : source;
}

export async function mockAuthRoutes(page: Page, options: MockAuthOptions = {}): Promise<void> {
  const isAdmin = options.isAdmin ?? false;
  let sessionCount = 0;

  await blockUnmockedApiRoutes(page);

  await page.route('**/api/v1/auth/login', async (route) => {
    await fulfillJson(route, makeTokenResponse(isAdmin));
  });

  await page.route('**/api/v1/auth/session', async (route) => {
    options.onSessionRequest?.(route.request().headers()['authorization']);
    sessionCount += 1;
    await fulfillJson(
      route,
      makeSessionResponse(isAdmin, `mock-session-${sessionCount}`, sessionCount),
    );
  });

  await page.route('**/api/v1/scenario/get-all', async (route) => {
    options.onScenariosRequest?.(route.request().headers()['authorization']);
    await fulfillJson(
      route,
      resolveList(options.scenarios, () => [makeScenario()]),
    );
  });

  await page.route('**/api/v1/scenario/get-by-id/*', async (route) => {
    const scenarios = resolveList(options.scenarios, () => [makeScenario()]);
    const idParam = Number(route.request().url().split('/').pop());
    const found = scenarios.find((s) => s.id === idParam) ?? scenarios[0];
    await fulfillJson(route, found);
  });

  await page.route('**/api/v1/scenario/*/agents', async (route) => {
    await fulfillJson(
      route,
      resolveList(options.agents, () => [makeAgent()]),
    );
  });
}

export async function loginThroughUi(
  page: Page,
  email = 'teacher@example.com',
  password = 'ValidPassword123!',
): Promise<void> {
  await page.goto('/');
  await page.getByPlaceholder('teacher@example.com').fill(email);
  await page.getByPlaceholder('••••••••').fill(password);
  await page.getByRole('button', { name: /sign in/i }).click();
}
