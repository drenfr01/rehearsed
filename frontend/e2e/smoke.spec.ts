import { test, expect, Page } from '@playwright/test';
import type { ChatResponse, SummaryFeedbackApiResponse } from '../src/app/core/api';
import {
  fulfillJson,
  loginThroughUi,
  makeAgent,
  makeChatAgent,
  makeChatPersonality,
  makeScenario,
  mockAuthRoutes,
} from './fixtures/api-mocks';

const MOCK_SCENARIO = makeScenario();
const MOCK_AGENT = makeAgent();
const MOCK_CHAT_AGENT = makeChatAgent();
const MOCK_CHAT_PERSONALITY = makeChatPersonality();

const MOCK_INITIAL_CHAT_RESPONSE: ChatResponse = {
  messages: [{ role: 'assistant', content: 'I put 3 fish in each tank!' }],
  student_responses: [
    {
      student_response: 'I put 3 fish in each tank!',
      student_details: MOCK_CHAT_AGENT,
      student_personality: MOCK_CHAT_PERSONALITY,
      audio_base64: '',
    },
  ],
  inline_feedback: [],
  interrupt_task: 'student_response',
  interrupt_value: 'I put 3 fish in each tank!',
  interrupt_value_type: 'text',
};

const MOCK_FOLLOWUP_CHAT_RESPONSE: ChatResponse = {
  messages: [
    {
      role: 'assistant',
      content: 'Because 4 tanks times 3 fish equals 12 fish!',
    },
  ],
  student_responses: [
    {
      student_response: 'Because 4 tanks times 3 fish equals 12 fish!',
      student_details: MOCK_CHAT_AGENT,
      student_personality: MOCK_CHAT_PERSONALITY,
      audio_base64: '',
    },
  ],
  inline_feedback: ['Nice move asking Maya to justify her grouping.'],
  interrupt_task: 'student_response',
  interrupt_value: 'Because 4 tanks times 3 fish equals 12 fish!',
  interrupt_value_type: 'text',
};

const MOCK_SUMMARY_CHAT_RESPONSE: ChatResponse = {
  messages: [],
  student_responses: [],
  inline_feedback: [],
  summary_feedback: {
    lesson_summary: 'Great division discussion with equal groups.',
    key_moments: 'Students justified their tank counts clearly.',
    overall_feedback: 'Strong questioning moves throughout.',
    your_strengths: 'Open-ended prompts',
    areas_for_growth: 'Invite peer critique',
    next_steps: 'Ask another student to compare strategies.',
    celebration: 'Awesome rehearsal!',
  },
  learning_goals_achieved: true,
};

async function mockClassroomChat(page: Page) {
  await page.route('**/api/v1/chatbot/chat', async (route) => {
    const body = route.request().postDataJSON() as {
      is_resumption?: boolean;
      resumption_text?: string;
    };

    const payload = !body.is_resumption
      ? MOCK_INITIAL_CHAT_RESPONSE
      : body.resumption_text === 'goals achieved'
        ? MOCK_SUMMARY_CHAT_RESPONSE
        : MOCK_FOLLOWUP_CHAT_RESPONSE;

    await fulfillJson(route, payload);
  });
}

test('Classroom smoke flow: login, select scenario, chat turn, feedback, and end scenario', async ({
  page,
}) => {
  await mockAuthRoutes(page, { scenarios: [MOCK_SCENARIO], agents: [MOCK_AGENT] });
  await mockClassroomChat(page);

  await loginThroughUi(page);
  await expect(page).toHaveURL(/\/app\/scenario-selection/);

  await expect(page.getByText('Fish Tank')).toBeVisible();
  await page.getByRole('button', { name: /view details/i }).click();
  await expect(page).toHaveURL(/\/app\/scenario-overview/);

  await page.getByRole('button', { name: /begin simulation/i }).click();
  await expect(page).toHaveURL(/\/app\/classroom/);

  await page
    .getByPlaceholder('Type your response or question to the students...')
    .fill('How do you know there are 3 fish per tank?');
  await page.getByRole('button', { name: /^submit$/i }).click();

  await expect(page.getByText('Because 4 tanks times 3 fish equals 12 fish!')).toBeVisible();
  await expect(page.getByText('Nice move asking Maya to justify her grouping.')).toBeVisible();

  await page.getByRole('button', { name: /^end$/i }).click();
  await expect(page.getByText('Great division discussion with equal groups.')).toBeVisible();
});

test('1-on-1 Live smoke flow: setup, WS connect, text turn, and summary feedback', async ({
  page,
}) => {
  await mockAuthRoutes(page, { scenarios: [MOCK_SCENARIO], agents: [MOCK_AGENT] });

  await page.routeWebSocket('**/api/v1/gemini-live/ws**', (ws) => {
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw)) as { type: string; content?: string };
      if (msg.type === 'setup') {
        ws.send(
          JSON.stringify({
            type: 'setup_complete',
            initial_prompt: 'How many fish go in each tank?',
          }),
        );
      } else if (msg.type === 'text') {
        ws.send(
          JSON.stringify({
            type: 'transcript_agent',
            text: 'I drew 4 tanks and shared the fish one by one!',
          }),
        );
        ws.send(JSON.stringify({ type: 'turn_complete' }));
      }
    });
  });

  await page.route('**/api/v1/gemini-live/summary-feedback', async (route) => {
    const response: SummaryFeedbackApiResponse = {
      summary_feedback: {
        lesson_summary: 'Focused 1-on-1 rehearsal with Maya.',
        key_moments: 'Maya explained her dealing strategy.',
        overall_feedback: 'Clear and supportive prompts.',
        your_strengths: 'Warm tone',
        areas_for_growth: 'Ask about remainders',
        next_steps: 'Try a larger total.',
        celebration: 'Well done!',
      },
    };
    await fulfillJson(route, response);
  });

  await loginThroughUi(page);
  await expect(page).toHaveURL(/\/app\/scenario-selection/);

  await page.goto('/app/one-on-one-setup');
  await page.getByRole('combobox').click();
  await page.getByRole('option', { name: 'Fish Tank' }).click();
  await page.getByText('Maya').click();
  await page.getByRole('button', { name: /begin conversation/i }).click();

  await expect(page).toHaveURL(/\/app\/one-on-one/);
  await expect(page.getByText('Live')).toBeVisible();

  await page.getByPlaceholder('Or just speak...').fill('Can you show me how you shared them?');
  await page.getByPlaceholder('Or just speak...').press('Enter');

  await expect(page.getByText('I drew 4 tanks and shared the fish one by one!')).toBeVisible();

  await page.getByRole('button', { name: /^end$/i }).click();
  await expect(page.getByText('Focused 1-on-1 rehearsal with Maya.')).toBeVisible();
});
