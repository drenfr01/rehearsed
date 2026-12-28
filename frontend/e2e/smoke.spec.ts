import { test, expect, Page } from '@playwright/test';

const MOCK_SCENARIO = {
  id: 1,
  name: 'Fish Tank',
  description: 'Equal groups division discussion.',
  overview: 'Practice eliciting student thinking about equal groups.',
  system_instructions: 'Simulate 3rd-grade math classroom.',
  initial_prompt: 'How many fish go in each tank?',
  teaching_objectives: 'Press students to explain their grouping.',
  created_at: '2026-01-01T00:00:00Z',
  owner_id: null,
  is_global: true,
};

const MOCK_AGENT = {
  id: 'agent-maya',
  name: 'Maya',
  scenario_id: 1,
  agent_personality_id: 1,
  agent_personality: {
    id: 1,
    name: 'Curious',
    personality_description: 'Eager to share visual grouping ideas.',
    created_at: '2026-01-01T00:00:00Z',
    owner_id: null,
    is_global: true,
  },
  voice: 'Aoede',
  display_text_color: 'teal',
  avatar_gcs_uri: '',
  objective: 'Understand division as equal groups.',
  instructions: 'Respond concisely.',
  constraints: 'Stay in character.',
  context: 'Grade 3 math.',
  created_at: '2026-01-01T00:00:00Z',
  owner_id: null,
  is_global: true,
};

async function mockAuthAndScenarios(page: Page) {
  await page.route('**/api/v1/auth/login', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        access_token: 'mock-user-token',
        token_type: 'bearer',
        expires_at: '2099-01-01T00:00:00Z',
        is_admin: false,
      }),
    });
  });

  await page.route('**/api/v1/auth/session', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        session_id: 'mock-session-1',
        name: 'Test Session',
        token: {
          access_token: 'mock-session-token',
          token_type: 'bearer',
          expires_at: '2099-01-01T00:00:00Z',
        },
      }),
    });
  });

  await page.route('**/api/v1/scenario/get-all', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([MOCK_SCENARIO]),
    });
  });

  await page.route('**/api/v1/scenario/set-current-by-id', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(MOCK_SCENARIO),
    });
  });

  await page.route('**/api/v1/scenario/1/agents', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([MOCK_AGENT]),
    });
  });
}

async function loginThroughUi(page: Page) {
  await page.goto('/');
  await page.getByPlaceholder('teacher@example.com').fill('teacher@example.com');
  await page.getByPlaceholder('••••••••').fill('ValidPassword123!');
  await page.getByRole('button', { name: /sign in/i }).click();
  await expect(page).toHaveURL(/\/app\/scenario-selection/);
}

test('Classroom smoke flow: login, select scenario, chat turn, feedback, and end scenario', async ({
  page,
}) => {
  await mockAuthAndScenarios(page);

  await page.route('**/api/v1/chatbot/chat', async (route) => {
    const body = route.request().postDataJSON() as {
      is_resumption?: boolean;
      resumption_text?: string;
    };

    if (!body.is_resumption) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          messages: [
            { role: 'assistant', content: 'I put 3 fish in each tank!', student_name: 'Maya' },
          ],
          student_responses: [
            {
              student_response: 'I put 3 fish in each tank!',
              student_details: MOCK_AGENT,
              student_personality: MOCK_AGENT.agent_personality,
              audio_base64: '',
            },
          ],
          inline_feedback: [],
          interrupt_task: 'student_response',
          interrupt_value: 'I put 3 fish in each tank!',
          interrupt_value_type: 'text',
        }),
      });
      return;
    }

    if (body.resumption_text === 'goals achieved') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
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
        }),
      });
      return;
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        messages: [
          {
            role: 'assistant',
            content: 'Because 4 tanks times 3 fish equals 12 fish!',
            student_name: 'Maya',
          },
        ],
        student_responses: [
          {
            student_response: 'Because 4 tanks times 3 fish equals 12 fish!',
            student_details: MOCK_AGENT,
            student_personality: MOCK_AGENT.agent_personality,
            audio_base64: '',
          },
        ],
        inline_feedback: ['Nice move asking Maya to justify her grouping.'],
        interrupt_task: 'student_response',
        interrupt_value: 'Because 4 tanks times 3 fish equals 12 fish!',
        interrupt_value_type: 'text',
      }),
    });
  });

  await loginThroughUi(page);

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
  await mockAuthAndScenarios(page);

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
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        summary_feedback: {
          lesson_summary: 'Focused 1-on-1 rehearsal with Maya.',
          key_moments: 'Maya explained her dealing strategy.',
          overall_feedback: 'Clear and supportive prompts.',
          your_strengths: 'Warm tone',
          areas_for_growth: 'Ask about remainders',
          next_steps: 'Try a larger total.',
          celebration: 'Well done!',
        },
      }),
    });
  });

  await loginThroughUi(page);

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
