import { TestBed } from '@angular/core/testing';
import { firstValueFrom, toArray } from 'rxjs';
import { AuthService } from './auth.service';
import { FETCH_FN, SseClient, SseHttpError } from './sse-client.service';

function makeStreamResponse(chunks: string[], status = 200): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(stream, {
    status,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

describe('SseClient', () => {
  let authSpy: jasmine.SpyObj<AuthService>;
  let fetchSpy: jasmine.Spy<typeof fetch>;
  let service: SseClient;

  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('token', 'bearer-jwt-token');
    authSpy = jasmine.createSpyObj<AuthService>('AuthService', ['logout']);
    fetchSpy = jasmine.createSpy<typeof fetch>('fetch');

    TestBed.configureTestingModule({
      providers: [
        { provide: AuthService, useValue: authSpy },
        { provide: FETCH_FN, useValue: fetchSpy },
      ],
    });
    service = TestBed.inject(SseClient);
  });

  afterEach(() => localStorage.clear());

  it('parses chunked SSE frames across split boundaries and ignores keep-alive comments', async () => {
    fetchSpy.and.resolveTo(
      makeStreamResponse([
        ': keep-alive\n\n',
        'event: student_text_delta\ndata: {"turn_id":"t1",',
        '"delta":"Hello "}\n\n',
        'event: done\ndata: {"turn_id":"t1","status":"completed"}\n\n',
      ]),
    );

    const events = await firstValueFrom(
      service.postStream('http://localhost/turn', { turn_id: 't1' }).pipe(toArray()),
    );

    expect(events).toEqual([
      { event: 'student_text_delta', data: { turn_id: 't1', delta: 'Hello ' } },
      { event: 'done', data: { turn_id: 't1', status: 'completed' } },
    ]);

    const [url, init] = fetchSpy.calls.mostRecent().args;
    expect(url).toBe('http://localhost/turn');
    const headers = init?.headers as Record<string, string>;
    expect(headers['Authorization']).toBe('Bearer bearer-jwt-token');
    expect(headers['Accept']).toBe('text/event-stream');
  });

  it('triggers AuthService.logout() on 401 responses', async () => {
    fetchSpy.and.resolveTo(
      new Response(JSON.stringify({ detail: 'Unauthorized' }), { status: 401 }),
    );

    await expectAsync(
      firstValueFrom(service.postStream('http://localhost/turn', {})),
    ).toBeRejectedWithError(SseHttpError, /Session expired/);

    expect(authSpy.logout).toHaveBeenCalledTimes(1);
  });

  it('maps 403, 409, and 429 statuses to typed SseHttpError instances', async () => {
    const cases: Array<[number, string, RegExp]> = [
      [403, JSON.stringify({ detail: 'Forbidden' }), /Access denied/],
      [409, JSON.stringify({ detail: 'Turn is already in progress.' }), /already in progress/],
      [429, '', /Too many requests/],
    ];

    for (const [status, body, matcher] of cases) {
      fetchSpy.and.resolveTo(new Response(body, { status }));
      let caught: unknown;
      try {
        await firstValueFrom(service.postStream('http://localhost/turn', {}));
      } catch (err) {
        caught = err;
      }
      expect(caught instanceof SseHttpError).toBeTrue();
      expect((caught as SseHttpError).status).toBe(status);
      expect((caught as SseHttpError).message).toMatch(matcher);
    }
  });

  it('aborts the underlying fetch when unsubscribed', () => {
    let capturedSignal: AbortSignal | undefined;
    fetchSpy.and.callFake((_url, init) => {
      capturedSignal = init?.signal ?? undefined;
      return new Promise<Response>(() => undefined);
    });

    const sub = service.postStream('http://localhost/turn', {}).subscribe();
    expect(capturedSignal).toBeDefined();
    expect(capturedSignal?.aborted).toBeFalse();

    sub.unsubscribe();
    expect(capturedSignal?.aborted).toBeTrue();
  });

  it('unlocks suspended AudioContext safely during submit gesture', () => {
    const resumeSpy = jasmine.createSpy('resume').and.resolveTo();
    class FakeAudioContext {
      state = 'suspended';
      resume = resumeSpy;
    }

    const orig = window.AudioContext;
    (window as unknown as { AudioContext: unknown }).AudioContext = FakeAudioContext;
    try {
      service.unlockAudioPlayback();
      expect(resumeSpy).toHaveBeenCalledTimes(1);
    } finally {
      (window as unknown as { AudioContext: unknown }).AudioContext = orig;
    }
  });
});
