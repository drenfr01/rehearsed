import type { Page, Route } from '@playwright/test';
import type {
  Agent,
  AgentLlmConfigResponse,
  AgentPersonality,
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

function base64UrlEncode(value: string): string {
  return btoa(value).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

/**
 * Build a valid 3-part base64url JWT so AuthService.readAdminFromToken()
 * accurately derives isAdmin() from the payload.
 */
export function createMockJwt(isAdmin: boolean): string {
  const header = base64UrlEncode(JSON.stringify({ alg: 'HS256', typ: 'JWT' }));
  const payload = base64UrlEncode(
    JSON.stringify({
      sub: isAdmin ? '1' : '2',
      is_admin: isAdmin,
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

export function makeTokenResponse(isAdmin: boolean): TokenResponse {
  return {
    access_token: createMockJwt(isAdmin),
    token_type: 'bearer',
    expires_at: FAR_FUTURE_TIMESTAMP,
    is_admin: isAdmin,
  };
}

export function makeSessionResponse(
  isAdmin: boolean,
  sessionId = 'mock-session-1',
): SessionResponse {
  return {
    session_id: sessionId,
    name: 'Test Session',
    token: {
      access_token: createMockJwt(isAdmin),
      token_type: 'bearer',
      expires_at: FAR_FUTURE_TIMESTAMP,
    },
  };
}

export function makeScenario(
  overrides: Partial<ScenarioWithOwnerResponse> = {},
): ScenarioWithOwnerResponse {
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

export function makeChatAgent(overrides: Partial<Agent> = {}): Agent {
  return {
    id: 'agent-maya',
    name: 'Maya',
    scenario_id: 1,
    agent_personality_id: 1,
    voice_id: 1,
    display_text_color: 'teal',
    avatar_gcs_uri: '',
    objective: 'Understand division as equal groups.',
    instructions: 'Respond concisely.',
    constraints: 'Stay in character.',
    context: 'Grade 3 math.',
    created_at: BASE_TIMESTAMP,
    owner_id: null,
    ...overrides,
  };
}

export function makeChatPersonality(overrides: Partial<AgentPersonality> = {}): AgentPersonality {
  return {
    id: 1,
    name: 'Curious',
    personality_description: 'Eager to share visual grouping ideas.',
    created_at: BASE_TIMESTAMP,
    owner_id: null,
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

export function makeLlmModels(): LlmModelResponse[] {
  return [
    {
      id: 1,
      name: 'gemini-helium',
      allowed_thinking_levels: ['minimal', 'low', 'medium', 'high'] satisfies ThinkingLevel[],
    },
    {
      id: 2,
      name: 'gemini-4-neon',
      allowed_thinking_levels: ['low', 'medium', 'high'] satisfies ThinkingLevel[],
    },
  ];
}

export function makeDefaultAgentLlmConfigs(): AgentLlmConfigResponse[] {
  const configs: Array<{ agent_type: AgentType; thinking_level: ThinkingLevel }> = [
    { agent_type: 'student_agent', thinking_level: 'low' },
    { agent_type: 'student_choice_agent', thinking_level: 'minimal' },
    { agent_type: 'voice_ingress', thinking_level: 'minimal' },
    { agent_type: 'inline_feedback', thinking_level: 'low' },
    { agent_type: 'summary_feedback', thinking_level: 'medium' },
  ];
  return configs.map((cfg) => ({
    agent_type: cfg.agent_type,
    llm_model_id: 1,
    llm_model_name: 'gemini-helium',
    thinking_level: cfg.thinking_level,
  }));
}

export interface MockAuthOptions {
  isAdmin?: boolean;
  scenarios?: ScenarioWithOwnerResponse[];
  agents?: AgentResponse[];
}

export async function mockAuthRoutes(page: Page, options: MockAuthOptions = {}): Promise<void> {
  const isAdmin = options.isAdmin ?? false;
  const scenarios = options.scenarios ?? [makeScenario()];
  const agents = options.agents ?? [makeAgent()];

  await page.route('**/api/v1/auth/login', async (route) => {
    await fulfillJson(route, makeTokenResponse(isAdmin));
  });

  await page.route('**/api/v1/auth/session', async (route) => {
    await fulfillJson(route, makeSessionResponse(isAdmin));
  });

  await page.route('**/api/v1/scenario/get-all', async (route) => {
    await fulfillJson(route, scenarios);
  });

  await page.route('**/api/v1/scenario/set-current-by-id', async (route) => {
    const body = route.request().postDataJSON() as { scenario_id?: number };
    const found = scenarios.find((s) => s.id === body.scenario_id) ?? scenarios[0];
    await fulfillJson(route, found);
  });

  await page.route('**/api/v1/scenario/*/agents', async (route) => {
    await fulfillJson(route, agents);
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
