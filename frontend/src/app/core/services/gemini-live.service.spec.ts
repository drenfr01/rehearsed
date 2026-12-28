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
  destination = {};
  createdSources: MockAudioBufferSourceNode[] = [];
  resume = jasmine.createSpy('resume').and.resolveTo();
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
}

describe('GeminiLiveService', () => {
  let service: GeminiLiveService;
  let httpMock: HttpTestingController;
  let originalWebSocket: typeof WebSocket;
  let originalAudioContext: typeof AudioContext;

  beforeEach(() => {
    localStorage.clear();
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
    it('sets error when no token exists in localStorage', async () => {
      await service.connect(1, 'agent-1');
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

      let workletOnMessage: ((ev: MessageEvent<Float32Array>) => void) | null = null;
      const mockWorkletNode = {
        connect: jasmine.createSpy('connect'),
        disconnect: jasmine.createSpy('disconnect'),
        port: {
          set onmessage(fn: (ev: MessageEvent<Float32Array>) => void) {
            workletOnMessage = fn;
          },
        },
      };
      const mockSource = {
        connect: jasmine.createSpy('connect'),
        disconnect: jasmine.createSpy('disconnect'),
      };
      const mockTrack = { stop: jasmine.createSpy('stop') };
      const origMediaDevices = navigator.mediaDevices;
      const origAudioWorkletNode = (window as unknown as { AudioWorkletNode?: unknown })
        .AudioWorkletNode;

      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: {
          getUserMedia: jasmine.createSpy('getUserMedia').and.resolveTo({
            getTracks: () => [mockTrack],
          }),
        },
      });
      const addModuleSpy = jasmine.createSpy('addModule').and.resolveTo();
      let capturedOptions: { processorOptions?: { chunkMs?: number } } | undefined;
      (MockAudioContext.prototype as unknown as Record<string, unknown>)['sampleRate'] = 48000;
      (MockAudioContext.prototype as unknown as Record<string, unknown>)[
        'createMediaStreamSource'
      ] = () => mockSource;
      (MockAudioContext.prototype as unknown as Record<string, unknown>)['audioWorklet'] = {
        addModule: addModuleSpy,
      };
      (window as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = function (
        _ctx: AudioContext,
        _name: string,
        opts: { processorOptions?: { chunkMs?: number } },
      ) {
        capturedOptions = opts;
        return mockWorkletNode;
      };

      try {
        await service.startRecording();
        expect(service.isRecording()).toBeTrue();
        expect(addModuleSpy).toHaveBeenCalledOnceWith('/worklets/pcm-processor.js');
        expect(capturedOptions?.processorOptions?.chunkMs).toBe(30);

        workletOnMessage!({
          data: new Float32Array([0, 0.5, -0.5, 1, -1]),
        } as MessageEvent<Float32Array>);
        const lastFrame = ws.sent[ws.sent.length - 1];
        expect(lastFrame instanceof ArrayBuffer).toBeTrue();
        expect((lastFrame as ArrayBuffer).byteLength).toBe(10);

        // Verify speech energy immediately flushes a pending debounced whiteboard sync.
        const wbService = TestBed.inject(WhiteboardService);
        wbService.stampEqualGroup(2, 'Tank A');
        service.scheduleWhiteboardSync(() => ({ base64: 'YWJj', mimeType: 'image/webp' }), 5000);
        workletOnMessage!({
          data: new Float32Array([0.4, -0.4, 0.4, -0.4]),
        } as MessageEvent<Float32Array>);
        const wbSent = ws.sent.find(
          (entry) => typeof entry === 'string' && entry.includes('"whiteboard_update"'),
        );
        expect(wbSent).toBeDefined();

        service.stopRecording();
        expect(mockTrack.stop).toHaveBeenCalled();
        expect(service.isRecording()).toBeFalse();
      } finally {
        Object.defineProperty(navigator, 'mediaDevices', {
          configurable: true,
          value: origMediaDevices,
        });
        (window as unknown as { AudioWorkletNode?: unknown }).AudioWorkletNode =
          origAudioWorkletNode;
      }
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
