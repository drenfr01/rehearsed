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

  await page.route('**/api/v1/scenario/get-by-id/1', async (route) => {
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

test('Classroom smoke flow: login, select scenario, SSE chat turn, feedback, and end session', async ({
  page,
}) => {
  await mockAuthAndScenarios(page);

  await page.route('**/api/v1/sessions', async (route) => {
    await route.fulfill({
      status: 201,
      contentType: 'application/json',
      body: JSON.stringify({
        id: 'mock-run-1',
        scenario_id: 1,
        mode: 'classroom',
        orchestrator_backend: 'adk',
      }),
    });
  });

  await page.route('**/api/v1/sessions/mock-run-1/turn', async (route) => {
    const body = route.request().postDataJSON() as { turn_id: string; teacher_text: string };
    const isInitial = body.teacher_text === 'How many fish go in each tank?';
    const text = isInitial
      ? 'I put 3 fish in each tank!'
      : 'Because 4 tanks times 3 fish equals 12 fish!';
    const feedback = isInitial ? [] : ['Nice move asking Maya to justify her grouping.'];

    const sseBody = [
      ': keep-alive\n\n',
      `event: student_text_delta\ndata: ${JSON.stringify({ turn_id: body.turn_id, delta: text, student_id: 'agent-maya', voice_name: 'Aoede' })}\n\n`,
      `event: student_response\ndata: ${JSON.stringify({ turn_id: body.turn_id, student_id: 'agent-maya', student_name: 'Maya', text })}\n\n`,
      `event: student_audio_chunk\ndata: ${JSON.stringify({ turn_id: body.turn_id, chunk_index: 0, audio_base64: 'AAAAAA==', sample_rate: 24000, mime_type: 'audio/pcm' })}\n\n`,
      ...(feedback.length > 0
        ? [
            `event: inline_feedback\ndata: ${JSON.stringify({ turn_id: body.turn_id, items: feedback })}\n\n`,
          ]
        : []),
      `event: done\ndata: ${JSON.stringify({ turn_id: body.turn_id, status: 'completed', board_version: 0, tts_ttfa_ms: 42 })}\n\n`,
    ].join('');

    await route.fulfill({
      status: 200,
      contentType: 'text/event-stream',
      body: sseBody,
    });
  });

  await page.route('**/api/v1/sessions/mock-run-1/summary-feedback', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        run_id: 'mock-run-1',
        summary_feedback: {
          lesson_summary: 'Great division discussion with equal groups.',
          key_moments: 'Students justified their tank counts clearly.',
          overall_feedback: 'Strong questioning moves throughout.',
          your_strengths: 'Open-ended prompts',
          areas_for_growth: 'Invite peer critique',
          next_steps: 'Ask another student to compare strategies.',
          celebration: 'Awesome rehearsal!',
        },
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

  await page.getByRole('button', { name: /^end session$/i }).click();
  await expect(page.getByText('Great division discussion with equal groups.')).toBeVisible();
});

test('1-on-1 Live smoke flow: setup, WS connect, text turn, and summary feedback', async ({
  page,
}) => {
  await mockAuthAndScenarios(page);

  await page.routeWebSocket('**/api/v1/gemini-live/ws', (ws) => {
    expect(ws.url()).not.toContain('token=');
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw)) as { type: string; token?: string; content?: string };
      if (msg.type === 'setup') {
        expect(msg.token).toBe('mock-session-token');
        ws.send(
          JSON.stringify({
            type: 'setup_complete',
            run_id: 'mock-live-run-1',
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

  await page.route('**/api/v1/sessions/mock-live-run-1/summary-feedback', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        run_id: 'mock-live-run-1',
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

test('Whiteboard classroom flow: toggle isolation, stamp/SSE update, refresh restore, and ZIP export', async ({
  page,
}) => {
  const wbScenario = {
    ...MOCK_SCENARIO,
    whiteboard_enabled: true,
    in_the_moment_feedback_enabled: false,
  };
  let savedVersion = 0;
  let savedElements: Array<Record<string, unknown>> = [];
  let exportedZipRequested = false;

  await mockAuthAndScenarios(page);
  await page.route('**/api/v1/scenario/get-all', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([wbScenario]),
    });
  });
  await page.route('**/api/v1/scenario/get-by-id/1', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(wbScenario),
    });
  });
  await page.route('**/api/v1/sessions', async (route) => {
    await route.fulfill({
      status: 201,
      contentType: 'application/json',
      body: JSON.stringify({
        id: 'mock-wb-run-1',
        scenario_id: 1,
        mode: 'classroom',
        orchestrator_backend: 'adk',
      }),
    });
  });
  await page.route('**/api/v1/sessions/mock-wb-run-1/whiteboard', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        run_id: 'mock-wb-run-1',
        board_version: savedVersion,
        elements: savedElements,
        freehand_strokes: [],
        narrated_board:
          savedElements.length > 0
            ? 'Board contains 1 element(s): Tank 1 with 3 items.'
            : 'Board has no structured elements yet.',
      }),
    });
  });
  await page.route('**/api/v1/sessions/mock-wb-run-1/turn', async (route) => {
    const body = route.request().postDataJSON() as { turn_id: string };
    savedVersion = 2;
    savedElements = [
      {
        id: 'el_tank_1',
        kind: 'equal_groups',
        created_by: 'agent-maya',
        created_at_turn: 2,
        last_modified_by: 'agent-maya',
        last_modified_at_turn: 2,
        params: { item_count: 3, label: 'Tank 1' },
      },
    ];
    const sseBody = [
      `event: student_response\ndata: ${JSON.stringify({ turn_id: body.turn_id, student_id: 'agent-maya', student_name: 'Maya', text: 'I drew Tank 1 with 3 fish!' })}\n\n`,
      `event: whiteboard_update\ndata: ${JSON.stringify({ turn_id: body.turn_id, board_version: savedVersion, elements: savedElements, freehand_strokes: [], narrated_board: 'Board contains 1 element(s): Tank 1 with 3 items.', student_actions: [], fallback_triggered: false })}\n\n`,
      `event: done\ndata: ${JSON.stringify({ turn_id: body.turn_id, status: 'completed', board_version: savedVersion })}\n\n`,
    ].join('');
    await route.fulfill({ status: 200, contentType: 'text/event-stream', body: sseBody });
  });
  await page.route('**/api/v1/sessions/mock-wb-run-1/export?format=zip', async (route) => {
    exportedZipRequested = true;
    await route.fulfill({
      status: 200,
      contentType: 'application/zip',
      body: Buffer.from('PK\x03\x04'),
    });
  });

  await loginThroughUi(page);
  await page.getByRole('button', { name: /view details/i }).click();
  await page.getByRole('button', { name: /begin simulation/i }).click();
  await expect(page).toHaveURL(/\/app\/classroom/);

  await expect(page.getByTestId('whiteboard-stage')).toBeVisible();
  await expect(page.getByText('Immediate Feedback')).toHaveCount(0);

  await page.getByRole('button', { name: '+ Group' }).click();
  await page
    .getByPlaceholder('Type your response or question to the students...')
    .fill('Check my group');
  await page.getByRole('button', { name: /^submit$/i }).click();

  await expect(page.getByTestId('whiteboard-narrator')).toContainText('Tank 1 with 3 items');
  await expect(page.getByTestId('whiteboard-version')).toContainText('v2');

  await page.reload();
  await expect(page.getByTestId('whiteboard-version')).toContainText('v2');
  await expect(page.getByTestId('whiteboard-narrator')).toContainText('Tank 1 with 3 items');

  await page.getByRole('button', { name: /export zip/i }).click();
  await expect.poll(() => exportedZipRequested).toBe(true);
});
