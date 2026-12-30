import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GeminiLiveService } from './gemini-live.service';
import { WhiteboardService } from './whiteboard.service';

class MockWebSocket {
  static OPEN = 1;
  static CLOSED = 3;
  static instances: MockWebSocket[] = [];

  url: string;
  binaryType = 'blob';
  readyState = 0;
  sent: Array<string | ArrayBuffer> = [];
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  closed = false;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string | ArrayBuffer): void {
    this.sent.push(data);
  }

  close(): void {
    this.closed = true;
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.(new CloseEvent('close'));
  }

  emitOpen(): void {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.(new Event('open'));
  }

  emitMessage(payload: unknown): void {
    this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(payload) }));
  }

  emitBinary(buffer: ArrayBuffer): void {
    this.onmessage?.(new MessageEvent('message', { data: buffer }));
  }

  emitError(): void {
    this.onerror?.(new Event('error'));
  }
}

class MockAudioBufferSourceNode {
  buffer: AudioBuffer | null = null;
  onended: (() => void) | null = null;
  connect = jasmine.createSpy('connect');
  disconnect = jasmine.createSpy('disconnect');
  start = jasmine.createSpy('start');
  stop = jasmine.createSpy('stop');
}

class MockAudioContext {
  static instances: MockAudioContext[] = [];
  state: AudioContextState = 'running';
  currentTime = 0;
  sampleRate = 48000;
  destination = {};
  createdSources: MockAudioBufferSourceNode[] = [];
  resume = jasmine.createSpy('resume').and.resolveTo();
  mediaStreamSource = {
    connect: jasmine.createSpy('connect'),
    disconnect: jasmine.createSpy('disconnect'),
  };
  audioWorklet = {
    addModule: jasmine.createSpy('addModule').and.resolveTo(),
  };
  close = jasmine.createSpy('close').and.callFake(() => {
    this.state = 'closed';
    return Promise.resolve();
  });

  constructor(_options?: AudioContextOptions) {
    MockAudioContext.instances.push(this);
  }

  createBuffer(_channels: number, length: number, sampleRate: number): AudioBuffer {
    const channelData = new Float32Array(length);
    return {
      duration: length / sampleRate,
      getChannelData: () => channelData,
    } as unknown as AudioBuffer;
  }

  createBufferSource(): AudioBufferSourceNode {
    const src = new MockAudioBufferSourceNode();
    this.createdSources.push(src);
    return src as unknown as AudioBufferSourceNode;
  }

  createMediaStreamSource(): MediaStreamAudioSourceNode {
    return this.mediaStreamSource as unknown as MediaStreamAudioSourceNode;
  }
}

function stubMediaDevices(getUserMedia: jasmine.Spy): () => void {
  const original = navigator.mediaDevices;
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: { getUserMedia },
  });
  return () => {
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: original,
    });
  };
}

function stubAudioWorkletNode(
  node: {
    connect: jasmine.Spy;
    disconnect: jasmine.Spy;
    port: { onmessage: ((ev: MessageEvent) => void) | null };
  },
  onConstruct?: (name: string, options?: AudioWorkletNodeOptions) => void,
): () => void {
  const win = window as unknown as { AudioWorkletNode?: unknown };
  const original = win.AudioWorkletNode;
  win.AudioWorkletNode = function (
    _ctx: AudioContext,
    name: string,
    options?: AudioWorkletNodeOptions,
  ) {
    onConstruct?.(name, options);
    return node;
  };
  return () => {
    win.AudioWorkletNode = original;
  };
}

describe('GeminiLiveService', () => {
  let service: GeminiLiveService;
  let httpMock: HttpTestingController;
  let originalWebSocket: typeof WebSocket;
  let originalAudioContext: typeof AudioContext;
  let cleanups: Array<() => void>;

  beforeEach(() => {
    localStorage.clear();
    cleanups = [];
    MockWebSocket.instances = [];
    MockAudioContext.instances = [];
    originalWebSocket = window.WebSocket;
    originalAudioContext = window.AudioContext;
    (window as unknown as { WebSocket: unknown }).WebSocket = MockWebSocket;
    (window as unknown as { AudioContext: unknown }).AudioContext = MockAudioContext;

    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(GeminiLiveService);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify();
    service.disconnect();
    cleanups.forEach((fn) => fn());
    (window as unknown as { WebSocket: unknown }).WebSocket = originalWebSocket;
    (window as unknown as { AudioContext: unknown }).AudioContext = originalAudioContext;
    localStorage.clear();
  });

  it('should be created with clean initial state', () => {
    expect(service).toBeTruthy();
    expect(service.connectionState()).toBe('disconnected');
    expect(service.transcript()).toEqual([]);
    expect(service.isRecording()).toBeFalse();
    expect(service.error()).toBe('');
    expect(service.runId()).toBeNull();
  });

  describe('connect', () => {
    it('rejects and sets error when no token exists in localStorage', async () => {
      await expectAsync(service.connect(1, 'agent-1')).toBeRejectedWithError('Not authenticated');
      expect(service.error()).toBe('Not authenticated');
      expect(service.connectionState()).toBe('error');
      expect(MockWebSocket.instances.length).toBe(0);
    });

    it('opens WS without query token, sends setup JWT frame, and tracks run_id', async () => {
      localStorage.setItem('token', 'tok-secret');
      const connectPromise = service.connect(7, 'student-a');

      const ws = MockWebSocket.instances[0];
      expect(ws.url).toContain('/api/v1/gemini-live/ws');
      expect(ws.url).not.toContain('token=');
      expect(ws.binaryType).toBe('arraybuffer');

      ws.emitOpen();
      expect(JSON.parse(String(ws.sent[0]))).toEqual({
        type: 'setup',
        token: 'tok-secret',
        scenario_id: 7,
        agent_id: 'student-a',
      });

      ws.emitMessage({
        type: 'setup_complete',
        run_id: 'live-run-42',
        initial_prompt: 'Welcome class!',
      });
      await connectPromise;

      expect(service.connectionState()).toBe('connected');
      expect(service.runId()).toBe('live-run-42');
      expect(service.transcript()[0].text).toBe('Welcome class!');
    });

    it('plays binary PCM downlink frames and stops immediately on interrupted', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete', run_id: 'r1' });
      await p;

      const pcm = new Int16Array([0, 16384, -16384, 0]);
      ws.emitBinary(pcm.buffer);
      ws.emitMessage({ type: 'transcript_agent', text: 'Talking...' });

      expect(MockAudioContext.instances.length).toBe(1);
      const source = MockAudioContext.instances[0].createdSources[0];
      expect(source.start).toHaveBeenCalled();

      ws.emitMessage({ type: 'interrupted' });
      expect(source.stop).toHaveBeenCalled();
    });

    it('handles session_ended reason cleanly', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete', run_id: 'r1' });
      await p;

      ws.emitMessage({ type: 'session_ended', reason: 'idle_timeout' });
      expect(service.connectionState()).toBe('disconnected');
      expect(service.error()).toContain('inactivity');
    });

    it('surfaces server error frames and rejects on socket error', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitMessage({ type: 'error', message: 'Setup failed' });
      expect(service.error()).toBe('Setup failed');

      ws.emitError();
      await expectAsync(p).toBeRejectedWithError('WebSocket connection failed');
      expect(service.connectionState()).toBe('error');
    });

    it('rejects connect promise if socket closes before setup completes', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'error', message: 'Maximum concurrent live sessions reached' });
      ws.close();

      await expectAsync(p).toBeRejectedWithError('Maximum concurrent live sessions reached');
      expect(service.connectionState()).toBe('error');
    });

    it('replaces streaming transcript deltas when is_final=true arrives instead of doubling text', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete', run_id: 'r1' });
      await p;

      ws.emitMessage({ type: 'transcript_agent', text: 'Hi ', is_final: false });
      ws.emitMessage({ type: 'transcript_agent', text: 'teacher!', is_final: false });
      ws.emitMessage({ type: 'transcript_agent', text: 'Hi teacher!', is_final: true });
      ws.emitMessage({ type: 'turn_complete' });

      expect(service.transcript().map((e) => `${e.role}:${e.text}`)).toEqual(['agent:Hi teacher!']);

      ws.emitMessage({ type: 'transcript_user', text: 'What is ', is_final: false });
      ws.emitMessage({ type: 'transcript_user', text: '12 / 3?', is_final: false });
      ws.emitMessage({ type: 'transcript_user', text: 'What is 12 / 3?', is_final: true });
      ws.emitMessage({ type: 'turn_complete' });

      expect(service.transcript().map((e) => `${e.role}:${e.text}`)).toEqual([
        'agent:Hi teacher!',
        'user:What is 12 / 3?',
      ]);
    });

    it('ignores delayed onclose from a previous socket after reconnecting', async () => {
      localStorage.setItem('token', 'tok');
      const p1 = service.connect(1, 'agent-1');
      const ws1 = MockWebSocket.instances[0];
      // Simulate real browser behavior where close() fires onclose asynchronously.
      ws1.close = () => {
        ws1.closed = true;
        ws1.readyState = MockWebSocket.CLOSED;
      };
      ws1.emitOpen();
      ws1.emitMessage({ type: 'setup_complete', run_id: 'r1', initial_prompt: 'Hello' });
      await p1;

      const p2 = service.connect(1, 'agent-1', 'r1');
      const ws2 = MockWebSocket.instances[1];
      ws2.emitOpen();
      ws2.emitMessage({ type: 'setup_complete', run_id: 'r1' });
      await p2;

      // Delayed close from stale ws1 must NOT clobber ws2 state or transcript.
      ws1.onclose?.(new CloseEvent('close'));

      expect(service.connectionState()).toBe('connected');
      expect(service.runId()).toBe('r1');
      expect(service.transcript().map((e) => e.text)).toEqual(['Hello']);
    });
  });

  describe('generateSummaryFeedback', () => {
    it('throws when no active runId exists', async () => {
      await expectAsync(service.generateSummaryFeedback()).toBeRejectedWithError(
        'No active live simulation run',
      );
    });

    it('POSTs empty body to unified sessions summary-feedback endpoint', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete', run_id: 'run-live-99' });
      await p;

      const feedbackPromise = service.generateSummaryFeedback();
      const req = httpMock.expectOne((r) =>
        r.url.includes('/api/v1/sessions/run-live-99/summary-feedback'),
      );
      expect(req.request.method).toBe('POST');
      expect(req.request.body).toEqual({});
      req.flush({ run_id: 'run-live-99', summary_feedback: 'Great 1-on-1!' });

      expect(await feedbackPromise).toBe('Great 1-on-1!');
    });
  });

  describe('startRecording', () => {
    it('captures microphone stream and sends binary PCM16 frames', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete', run_id: 'r1' });
      await p;

      const mockTrack = { stop: jasmine.createSpy('stop') };
      const mockWorkletNode = {
        connect: jasmine.createSpy('connect'),
        disconnect: jasmine.createSpy('disconnect'),
        port: { onmessage: null as ((ev: MessageEvent) => void) | null },
      };

      let capturedProcessorName = '';
      let capturedOptions: AudioWorkletNodeOptions | undefined;
      cleanups.push(
        stubMediaDevices(
          jasmine.createSpy('getUserMedia').and.resolveTo({ getTracks: () => [mockTrack] }),
        ),
        stubAudioWorkletNode(mockWorkletNode, (name, options) => {
          capturedProcessorName = name;
          capturedOptions = options;
        }),
      );

      await service.startRecording();
      expect(service.isRecording()).toBeTrue();
      const recordingCtx = MockAudioContext.instances[MockAudioContext.instances.length - 1];
      expect(recordingCtx.audioWorklet.addModule).toHaveBeenCalledOnceWith(
        new URL('worklets/pcm-processor.js', document.baseURI).href,
      );
      expect(capturedProcessorName).toBe('pcm-processor');
      expect((capturedOptions?.processorOptions as { chunkMs?: number } | undefined)?.chunkMs).toBe(
        30,
      );

      mockWorkletNode.port.onmessage!({
        data: new Float32Array([0, 0.5, -0.5, 1, -1]),
      } as MessageEvent);
      const lastFrame = ws.sent[ws.sent.length - 1];
      expect(lastFrame instanceof ArrayBuffer).toBeTrue();
      expect((lastFrame as ArrayBuffer).byteLength).toBe(10);

      // Single noise spike does not flush; 2 consecutive speech frames flush immediately.
      const wbService = TestBed.inject(WhiteboardService);
      wbService.stampEqualGroup(2, 'Tank A');
      service.scheduleWhiteboardSync(() => ({ base64: 'YWJj', mimeType: 'image/webp' }), 5000);
      mockWorkletNode.port.onmessage!({
        data: new Float32Array([0.4, -0.4, 0.4, -0.4]),
      } as MessageEvent<Float32Array>);
      expect(
        ws.sent.find((entry) => typeof entry === 'string' && entry.includes('"whiteboard_update"')),
      ).toBeUndefined();

      mockWorkletNode.port.onmessage!({
        data: new Float32Array([0.4, -0.4, 0.4, -0.4]),
      } as MessageEvent<Float32Array>);
      const wbSent = ws.sent.find(
        (entry) => typeof entry === 'string' && entry.includes('"whiteboard_update"'),
      );
      expect(wbSent).toBeDefined();

      service.stopRecording();
      expect(mockTrack.stop).toHaveBeenCalled();
      expect(service.isRecording()).toBeFalse();
    });

    it('sets error when microphone access is denied', async () => {
      cleanups.push(
        stubMediaDevices(jasmine.createSpy('getUserMedia').and.rejectWith(new Error('denied'))),
      );

      await expectAsync(service.startRecording()).toBeRejectedWithError('denied');
      expect(service.error()).toBe('Microphone access denied');
    });

    it('resumes a suspended AudioContext before enabling recording', async () => {
      const mockTrack = { stop: jasmine.createSpy('stop') };
      const mockWorkletNode = {
        connect: jasmine.createSpy('connect'),
        disconnect: jasmine.createSpy('disconnect'),
        port: { onmessage: null as ((ev: MessageEvent) => void) | null },
      };
      cleanups.push(
        stubMediaDevices(
          jasmine.createSpy('getUserMedia').and.resolveTo({ getTracks: () => [mockTrack] }),
        ),
        stubAudioWorkletNode(mockWorkletNode),
      );

      const OrigCtx = window.AudioContext;
      class SuspendedAudioContext extends MockAudioContext {
        override state: AudioContextState = 'suspended';
        override resume = jasmine.createSpy('resume').and.callFake(() => {
          this.state = 'running';
          return Promise.resolve();
        });
      }
      (window as unknown as { AudioContext: unknown }).AudioContext = SuspendedAudioContext;
      try {
        await service.startRecording();
      } finally {
        (window as unknown as { AudioContext: unknown }).AudioContext = OrigCtx;
      }

      const ctx = MockAudioContext.instances[MockAudioContext.instances.length - 1];
      expect(ctx.resume).toHaveBeenCalledTimes(1);
      expect(service.isRecording()).toBeTrue();
    });

    it('stops media tracks and closes AudioContext when AudioWorklet loading fails', async () => {
      const mockTrack = { stop: jasmine.createSpy('stop') };
      cleanups.push(
        stubMediaDevices(
          jasmine.createSpy('getUserMedia').and.resolveTo({ getTracks: () => [mockTrack] }),
        ),
      );

      const OrigCtx = window.AudioContext;
      class FailingWorkletAudioContext extends MockAudioContext {
        override audioWorklet = {
          addModule: jasmine.createSpy('addModule').and.rejectWith(new Error('worklet failed')),
        };
      }
      (window as unknown as { AudioContext: unknown }).AudioContext = FailingWorkletAudioContext;
      try {
        await expectAsync(service.startRecording()).toBeRejectedWithError('worklet failed');
      } finally {
        (window as unknown as { AudioContext: unknown }).AudioContext = OrigCtx;
      }

      expect(mockTrack.stop).toHaveBeenCalled();
      expect(service.isRecording()).toBeFalse();
      expect(service.error()).toContain('worklet failed');
      expect(
        MockAudioContext.instances[MockAudioContext.instances.length - 1].close,
      ).toHaveBeenCalled();
    });
  });

  describe('whiteboard sync', () => {
    it('routes inbound whiteboard_update/conflict and flushes on sendText', async () => {
      localStorage.setItem('token', 'tok');
      const wbService = TestBed.inject(WhiteboardService);
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete', run_id: 'r-wb', whiteboard_enabled: true });
      await p;

      ws.emitMessage({
        type: 'whiteboard_update',
        turn_id: 't1',
        board_version: 2,
        elements: [],
        freehand_strokes: [],
        narrated_board: 'Empty board.',
        student_actions: [],
        fallback_triggered: false,
      });
      expect(wbService.boardVersion()).toBe(2);

      ws.emitMessage({
        type: 'whiteboard_conflict',
        message: 'Conflict',
        board_version: 3,
        elements: [],
        freehand_strokes: [],
      });
      expect(wbService.boardVersion()).toBe(3);

      wbService.stampEqualGroup(4, 'Tank B');
      service.scheduleWhiteboardSync(() => null, 5000);
      service.sendText('Check Tank B');
      const sentTypes = ws.sent
        .filter((f): f is string => typeof f === 'string')
        .map((f) => (JSON.parse(f) as { type: string }).type);
      expect(sentTypes.indexOf('whiteboard_update')).toBeLessThan(sentTypes.indexOf('text'));
    });
  });
});
