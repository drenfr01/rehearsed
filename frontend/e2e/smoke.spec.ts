import { expect, Page, test } from '@playwright/test';
import type { SessionSummaryFeedbackResponse } from '../src/app/core/api';
import {
  fulfillJson,
  loginThroughUi,
  makeAgent,
  makeScenario,
  mockAuthRoutes,
} from './fixtures/api-mocks';

const MOCK_SCENARIO = makeScenario();
const MOCK_AGENT = makeAgent();

function ssePayload(events: Array<{ event: string; data: Record<string, unknown> }>): string {
  return events
    .map((item) => `event: ${item.event}\ndata: ${JSON.stringify(item.data)}\n\n`)
    .join('');
}

async function mockClassroomSse(page: Page): Promise<void> {
  await page.route('**/api/v1/sessions', async (route) => {
    if (route.request().method() === 'POST') {
      await fulfillJson(
        route,
        {
          id: 'run-e2e-1',
          user_id: 2,
          scenario_id: MOCK_SCENARIO.id,
          mode: 'classroom',
          orchestrator_backend: 'adk',
          research_subject_id: 'subj_e2e',
          app_version: 'test',
          prompt_template_version: 'v1',
          scenario_snapshot: {},
          resolved_llm_config: {},
          created_at: '2026-01-01T00:00:00Z',
        },
        201,
      );
      return;
    }
    await route.continue();
  });

  await page.route('**/api/v1/sessions/run-e2e-1/turn', async (route) => {
    const body = route.request().postDataJSON() as { turn_id: string; teacher_text: string };
    const isInitial = body.teacher_text === MOCK_SCENARIO.initial_prompt;
    const reply = isInitial
      ? 'I think 12 divided by 3 gives 4 tanks.'
      : 'Because 4 tanks times 3 fish equals 12 fish!';
    const feedback = isInitial
      ? 'Ask students to explain what each number represents.'
      : 'Nice move asking Maya to justify her grouping.';

    await route.fulfill({
      status: 200,
      contentType: 'text/event-stream',
      body: ssePayload([
        {
          event: 'student_text_delta',
          data: {
            turn_id: body.turn_id,
            delta: reply,
            student_id: MOCK_AGENT.id,
            student_name: MOCK_AGENT.name,
            voice_name: 'Aoede',
          },
        },
        {
          event: 'student_response',
          data: {
            turn_id: body.turn_id,
            student_id: MOCK_AGENT.id,
            student_name: MOCK_AGENT.name,
            text: reply,
          },
        },
        {
          event: 'student_audio_chunk',
          data: {
            turn_id: body.turn_id,
            chunk_index: 0,
            audio_base64: 'AAAAAA==',
            sample_rate: 24000,
            mime_type: 'audio/pcm',
          },
        },
        { event: 'inline_feedback', data: { turn_id: body.turn_id, items: [feedback] } },
        {
          event: 'done',
          data: {
            turn_id: body.turn_id,
            status: 'completed',
            board_version: 0,
            tts_ttfa_ms: 42,
          },
        },
      ]),
    });
  });

  await page.route('**/api/v1/sessions/run-e2e-1/summary-feedback', async (route) => {
    await fulfillJson(route, {
      run_id: 'run-e2e-1',
      summary_feedback: {
        lesson_summary: 'Great division discussion with equal groups.',
        key_moments: 'Students justified their tank counts clearly.',
        overall_feedback: 'Strong questioning moves throughout.',
        your_strengths: 'Open-ended prompts',
        areas_for_growth: 'Invite peer critique',
        next_steps: 'Ask another student to compare strategies.',
        celebration: 'Awesome rehearsal!',
      },
    });
  });
}

test('Classroom smoke flow: login, select scenario, SSE turn, feedback, and end scenario', async ({
  page,
}) => {
  await mockAuthRoutes(page, { scenarios: [MOCK_SCENARIO], agents: [MOCK_AGENT] });
  await mockClassroomSse(page);

  await loginThroughUi(page);
  await expect(page).toHaveURL(/\/app\/scenario-selection/);

  await expect(page.getByText('Fish Tank')).toBeVisible();
  await page.getByRole('button', { name: /view details/i }).click();
  await expect(page).toHaveURL(/\/app\/scenario-overview/);

  await page.getByRole('button', { name: /begin simulation/i }).click();
  await expect(page).toHaveURL(/\/app\/classroom/);
  await expect(page.getByText('I think 12 divided by 3 gives 4 tanks.')).toBeVisible();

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

  await page.routeWebSocket('**/api/v1/gemini-live/ws', (ws) => {
    expect(ws.url()).not.toContain('token=');
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw)) as { type: string; token?: string; content?: string };
      if (msg.type === 'setup') {
        expect(msg.token).toBeTruthy();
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
    const response: SessionSummaryFeedbackResponse = {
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

test('Whiteboard classroom flow: toggle isolation, draw/stamp/SSE update, 409 conflict, refresh restore, and ZIP export', async ({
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
  let turnCount = 0;
  let capturedTurnPayload: Record<string, unknown> | null = null;

  await mockAuthRoutes(page, { scenarios: [wbScenario], agents: [MOCK_AGENT] });
  await page.route('**/api/v1/sessions', async (route) => {
    if (route.request().method() === 'POST') {
      await fulfillJson(
        route,
        {
          id: 'mock-wb-run-1',
          user_id: 2,
          scenario_id: wbScenario.id,
          mode: 'classroom',
          orchestrator_backend: 'adk',
          research_subject_id: 'subj_wb',
          app_version: 'test',
          prompt_template_version: 'v1',
          scenario_snapshot: {},
          resolved_llm_config: {},
          created_at: '2026-01-01T00:00:00Z',
        },
        201,
      );
      return;
    }
    await route.continue();
  });
  await page.route('**/api/v1/sessions/mock-wb-run-1/whiteboard', async (route) => {
    await fulfillJson(route, {
      run_id: 'mock-wb-run-1',
      board_version: savedVersion,
      elements: savedElements,
      freehand_strokes: [],
      narrated_board:
        savedElements.length > 0
          ? 'Board contains 1 element(s): Tank 1 with 3 items.'
          : 'Board has no structured elements yet.',
    });
  });
  await page.route('**/api/v1/sessions/mock-wb-run-1/turn', async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown> & { turn_id: string };
    turnCount += 1;
    if (turnCount === 2) {
      capturedTurnPayload = body;
      savedVersion = 2;
      savedElements = [
        {
          id: 'el_tank_1',
          kind: 'equal_groups',
          created_by: MOCK_AGENT.id,
          created_at_turn: 2,
          last_modified_by: MOCK_AGENT.id,
          last_modified_at_turn: 2,
          params: { item_count: 3, label: 'Tank 1' },
        },
      ];
    } else if (turnCount === 3) {
      // Simulate 409 optimistic concurrency conflict on the third turn
      savedVersion = 3;
      await fulfillJson(
        route,
        {
          detail: {
            message: 'Whiteboard version conflict.',
            board_version: savedVersion,
            elements: savedElements,
            freehand_strokes: [],
          },
        },
        409,
      );
      return;
    }

    const sseBody = ssePayload([
      {
        event: 'student_response',
        data: {
          turn_id: body.turn_id,
          student_id: MOCK_AGENT.id,
          student_name: MOCK_AGENT.name,
          text: 'I drew Tank 1 with 3 fish!',
        },
      },
      {
        event: 'whiteboard_update',
        data: {
          turn_id: body.turn_id,
          board_version: savedVersion,
          elements: savedElements,
          freehand_strokes: [],
          narrated_board:
            savedElements.length > 0
              ? 'Board contains 1 element(s): Tank 1 with 3 items.'
              : 'Board has no structured elements yet.',
          student_actions: [],
          fallback_triggered: false,
        },
      },
      {
        event: 'done',
        data: { turn_id: body.turn_id, status: 'completed', board_version: savedVersion },
      },
    ]);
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

  const stage = page.getByTestId('whiteboard-stage');
  await expect(stage).toBeVisible();
  await expect(page.getByText('Immediate Feedback')).toHaveCount(0);

  // Draw a freehand stroke on the Konva canvas and stamp a group
  const box = await stage.boundingBox();
  expect(box).not.toBeNull();
  await page.mouse.move(box!.x + 40, box!.y + 40);
  await page.mouse.down();
  await page.mouse.move(box!.x + 140, box!.y + 90, { steps: 5 });
  await page.mouse.up();

  await page.getByRole('button', { name: '+ Group' }).click();
  await page
    .getByPlaceholder('Type your response or question to the students...')
    .fill('Check my group');
  await page.getByRole('button', { name: /^submit$/i }).click();

  await expect(page.getByTestId('whiteboard-narrator')).toContainText('Tank 1 with 3 items');
  await expect(page.getByTestId('whiteboard-version')).toContainText('v2');
  expect(capturedTurnPayload).not.toBeNull();
  expect(Array.isArray(capturedTurnPayload!['board_diff'])).toBe(true);
  expect((capturedTurnPayload!['board_diff'] as unknown[]).length).toBe(1);
  expect(capturedTurnPayload!['freehand_changed']).toBe(true);
  expect(typeof capturedTurnPayload!['snapshot_base64']).toBe('string');

  // Trigger 409 conflict and verify conflict banner & updated server version
  await page.getByRole('button', { name: '+ Line' }).click();
  await page
    .getByPlaceholder('Type your response or question to the students...')
    .fill('Trigger conflict');
  await page.getByRole('button', { name: /^submit$/i }).click();
  await expect(
    page.getByRole('alert').filter({ hasText: /unsent marks were kept/i }),
  ).toBeVisible();
  await expect(page.getByTestId('whiteboard-version')).toContainText('v3');

  // Refresh restores authoritative board state from GET /whiteboard
  await page.reload();
  await expect(page.getByTestId('whiteboard-version')).toContainText('v3');
  await expect(page.getByTestId('whiteboard-narrator')).toContainText('Tank 1 with 3 items');

  // Exercise Pin, Label (empty warning + apply), and Erase tools on the restored element
  const restoredChip = page.getByTestId('board-element-el_tank_1');
  await page.getByRole('button', { name: 'Pin', exact: true }).click();
  await expect(page.getByTestId('whiteboard-tool-hint')).toContainText(/pin or unpin/i);
  await restoredChip.click();
  await expect(restoredChip).toHaveAttribute('aria-pressed', 'true');

  await page.getByRole('button', { name: 'Label', exact: true }).click();
  await restoredChip.click();
  await expect(page.getByTestId('whiteboard-label-warning')).toBeVisible();
  await page.getByLabel('Stamp or element label').fill('Tank Renamed');
  await restoredChip.click();
  await expect(restoredChip).toContainText('Tank Renamed');

  await page.getByRole('button', { name: 'Erase', exact: true }).click();
  await restoredChip.click();
  await expect(restoredChip).toHaveCount(0);

  await page.getByRole('button', { name: /export zip/i }).click();
  await expect.poll(() => exportedZipRequested).toBe(true);
});

test('1-on-1 Live whiteboard flow: stamp syncs over WS, student update renders, and conflict reconciles', async ({
  page,
}) => {
  const wbScenario = {
    ...MOCK_SCENARIO,
    whiteboard_enabled: true,
  };
  let receivedWhiteboardUpdate = false;

  await mockAuthRoutes(page, { scenarios: [wbScenario], agents: [MOCK_AGENT] });
  await page.route('**/api/v1/sessions/mock-live-wb-1/whiteboard', async (route) => {
    await fulfillJson(route, {
      run_id: 'mock-live-wb-1',
      board_version: 0,
      elements: [],
      freehand_strokes: [],
      narrated_board: 'Board has no structured elements yet.',
    });
  });

  await page.routeWebSocket('**/api/v1/gemini-live/ws', (ws) => {
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw)) as { type: string; board_diff?: unknown[] };
      if (msg.type === 'setup') {
        ws.send(
          JSON.stringify({
            type: 'setup_complete',
            run_id: 'mock-live-wb-1',
            initial_prompt: 'Show equal groups on the board.',
            whiteboard_enabled: true,
          }),
        );
      } else if (msg.type === 'whiteboard_update') {
        receivedWhiteboardUpdate = true;
        ws.send(
          JSON.stringify({
            type: 'whiteboard_update',
            turn_id: 'live-t-1',
            board_version: 2,
            elements: [
              {
                id: 'el_live_student_1',
                kind: 'equal_groups',
                created_by: MOCK_AGENT.id,
                created_at_turn: 2,
                last_modified_by: MOCK_AGENT.id,
                last_modified_at_turn: 2,
                params: { item_count: 4, label: 'Maya Live Tank' },
              },
            ],
            freehand_strokes: [],
            narrated_board: 'Board contains 1 element(s): Maya Live Tank with 4 items.',
            student_actions: [],
            fallback_triggered: false,
          }),
        );
      } else if (msg.type === 'text') {
        ws.send(
          JSON.stringify({
            type: 'whiteboard_conflict',
            message: 'Whiteboard version conflict.',
            board_version: 3,
            elements: [],
            freehand_strokes: [],
          }),
        );
      }
    });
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
  await expect(page.getByTestId('whiteboard-stage')).toBeVisible();

  const layoutBoxes = await page.evaluate(() => {
    const rect = (sel: string) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width };
    };
    return {
      card: rect('.conversation-card'),
      chat: rect('.chat-pane'),
      wb: rect('.whiteboard-pane'),
      voice: rect('.voice-control-area'),
      stage: rect('[data-testid="whiteboard-stage"]'),
      frame: rect('.stage-frame'),
    };
  });
  expect(layoutBoxes.chat).not.toBeNull();
  expect(layoutBoxes.wb).not.toBeNull();
  expect(Math.abs(layoutBoxes.wb!.top - layoutBoxes.chat!.top)).toBeLessThanOrEqual(2);
  expect(layoutBoxes.voice!.bottom).toBeLessThanOrEqual(layoutBoxes.card!.bottom + 2);
  expect(layoutBoxes.stage!.width).toBeLessThanOrEqual(layoutBoxes.frame!.width + 1);

  await page.getByRole('button', { name: '+ Group' }).click();
  await expect.poll(() => receivedWhiteboardUpdate, { timeout: 5000 }).toBe(true);
  await expect(page.getByTestId('whiteboard-version')).toContainText('v2');
  await expect(page.getByTestId('whiteboard-narrator')).toContainText(
    'Maya Live Tank with 4 items',
  );

  await page.getByPlaceholder('Or just speak...').fill('Check conflict');
  await page.getByPlaceholder('Or just speak...').press('Enter');
  await expect(
    page.getByRole('alert').filter({ hasText: /unsent marks were kept/i }),
  ).toBeVisible();
  await expect(page.getByTestId('whiteboard-version')).toContainText('v3');
});

test('Classroom renders messages, whiteboard, and immediate feedback side by side without clipping', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const bothScenario = {
    ...MOCK_SCENARIO,
    whiteboard_enabled: true,
    in_the_moment_feedback_enabled: true,
  };
  await mockAuthRoutes(page, { scenarios: [bothScenario], agents: [MOCK_AGENT] });
  await page.route('**/api/v1/sessions', async (route) => {
    if (route.request().method() === 'POST') {
      await fulfillJson(
        route,
        {
          id: 'mock-both-run-1',
          user_id: 2,
          scenario_id: bothScenario.id,
          mode: 'classroom',
          orchestrator_backend: 'adk',
          research_subject_id: 'subj_both',
          app_version: 'test',
          prompt_template_version: 'v1',
          scenario_snapshot: {},
          resolved_llm_config: {},
          created_at: '2026-01-01T00:00:00Z',
        },
        201,
      );
      return;
    }
    await route.continue();
  });
  await page.route('**/api/v1/sessions/mock-both-run-1/whiteboard', async (route) => {
    await fulfillJson(route, {
      run_id: 'mock-both-run-1',
      board_version: 0,
      elements: [],
      freehand_strokes: [],
      narrated_board: 'Board has no structured elements yet.',
    });
  });
  await page.route('**/api/v1/sessions/mock-both-run-1/turn', async (route) => {
    const body = route.request().postDataJSON() as { turn_id: string };
    await route.fulfill({
      status: 200,
      contentType: 'text/event-stream',
      body: ssePayload([
        {
          event: 'student_response',
          data: {
            turn_id: body.turn_id,
            student_id: MOCK_AGENT.id,
            student_name: MOCK_AGENT.name,
            text: 'I see 4 tanks.',
          },
        },
        {
          event: 'inline_feedback',
          data: { turn_id: body.turn_id, items: ['Great opening question!'] },
        },
        { event: 'done', data: { turn_id: body.turn_id, status: 'completed', board_version: 0 } },
      ]),
    });
  });

  await loginThroughUi(page);
  await page.getByRole('button', { name: /view details/i }).click();
  await page.getByRole('button', { name: /begin simulation/i }).click();
  await expect(page).toHaveURL(/\/app\/classroom/);

  await expect(page.getByText('Immediate Feedback')).toBeVisible();
  await expect(page.getByText('Great opening question!')).toBeVisible();
  await expect(page.getByTestId('whiteboard-stage')).toBeVisible();

  const boxes = await page.evaluate(() => {
    const rect = (sel: string) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { left: r.left, right: r.right, top: r.top, width: r.width, height: r.height };
    };
    const whiteboardCol = document.querySelector('.whiteboard-column');
    return {
      layout: rect('.two-column-layout'),
      messages: rect('.messages-column'),
      whiteboard: rect('.whiteboard-column'),
      feedback: rect('.feedback-column'),
      stage: rect('[data-testid="whiteboard-stage"]'),
      frame: rect('.stage-frame'),
      toolbar: rect('.whiteboard-toolbar'),
      whiteboardOverflowX: whiteboardCol
        ? whiteboardCol.scrollWidth - whiteboardCol.clientWidth
        : 0,
    };
  });

  expect(boxes.messages).not.toBeNull();
  expect(boxes.whiteboard).not.toBeNull();
  expect(boxes.feedback).not.toBeNull();
  expect(Math.abs(boxes.whiteboard!.top - boxes.messages!.top)).toBeLessThanOrEqual(2);
  expect(Math.abs(boxes.feedback!.top - boxes.messages!.top)).toBeLessThanOrEqual(2);
  expect(boxes.feedback!.right).toBeLessThanOrEqual(boxes.layout!.right + 2);
  expect(boxes.feedback!.height).toBeGreaterThan(200);
  expect(boxes.stage!.width).toBeLessThanOrEqual(boxes.frame!.width + 1);
  expect(boxes.toolbar!.right).toBeLessThanOrEqual(boxes.whiteboard!.right + 1);
  expect(boxes.whiteboardOverflowX).toBeLessThanOrEqual(1);
});
