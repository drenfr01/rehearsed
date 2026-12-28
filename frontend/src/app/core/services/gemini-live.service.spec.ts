import { TestBed } from '@angular/core/testing';
import { GeminiLiveService } from './gemini-live.service';

class MockWebSocket {
  static OPEN = 1;
  static CLOSED = 3;
  static instances: MockWebSocket[] = [];

  url: string;
  readyState = 0;
  sent: string[] = [];
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  closed = false;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string) {
    this.sent.push(data);
  }

  close() {
    this.closed = true;
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.(new CloseEvent('close'));
  }

  emitOpen() {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.(new Event('open'));
  }

  emitMessage(payload: unknown) {
    this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(payload) }));
  }

  emitError() {
    this.onerror?.(new Event('error'));
  }
}

class MockAudioBufferSourceNode {
  buffer: AudioBuffer | null = null;
  connect = jasmine.createSpy('connect');
  start = jasmine.createSpy('start');
}

class MockAudioContext {
  static instances: MockAudioContext[] = [];
  state: AudioContextState = 'running';
  currentTime = 0;
  destination = {};
  createdSources: MockAudioBufferSourceNode[] = [];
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

    TestBed.configureTestingModule({});
    service = TestBed.inject(GeminiLiveService);
  });

  afterEach(() => {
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
  });

  describe('connect', () => {
    it('sets error when no token exists in localStorage', async () => {
      await service.connect(1, 'agent-1');
      expect(service.error()).toBe('Not authenticated');
      expect(service.connectionState()).toBe('error');
      expect(MockWebSocket.instances.length).toBe(0);
    });

    it('opens WS with token, sends setup frame, and handles setup_complete', async () => {
      localStorage.setItem('token', 'tok 123');
      const connectPromise = service.connect(7, 'student-a');

      expect(MockWebSocket.instances.length).toBe(1);
      const ws = MockWebSocket.instances[0];
      expect(ws.url).toContain('/api/v1/gemini-live/ws?token=tok%20123');
      expect(service.connectionState()).toBe('connecting');

      ws.emitOpen();
      expect(JSON.parse(ws.sent[0])).toEqual({
        type: 'setup',
        scenario_id: 7,
        agent_id: 'student-a',
      });

      ws.emitMessage({ type: 'setup_complete', initial_prompt: 'Welcome class!' });
      await connectPromise;

      expect(service.connectionState()).toBe('connected');
      expect(service.transcript().length).toBe(1);
      expect(service.transcript()[0].role).toBe('user');
      expect(service.transcript()[0].text).toBe('Welcome class!');
    });

    it('accumulates transcript chunks and splits turns on turn_complete', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete' });
      await p;

      ws.emitMessage({ type: 'transcript_user', text: 'Hello ' });
      ws.emitMessage({ type: 'transcript_user', text: 'Maya' });
      ws.emitMessage({ type: 'transcript_agent', text: 'Hi ' });
      ws.emitMessage({ type: 'transcript_agent', text: 'teacher!' });
      ws.emitMessage({ type: 'turn_complete' });
      ws.emitMessage({ type: 'transcript_user', text: 'Next question' });

      const entries = service.transcript();
      expect(entries.length).toBe(3);
      expect(entries[0].text).toBe('Hello Maya');
      expect(entries[1].text).toBe('Hi teacher!');
      expect(entries[2].text).toBe('Next question');
    });

    it('schedules base64 PCM audio playback on audio frame', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete' });
      await p;

      const pcm = new Int16Array([0, 16384, -16384, 0]);
      const bytes = new Uint8Array(pcm.buffer);
      let binary = '';
      bytes.forEach((b) => (binary += String.fromCharCode(b)));
      ws.emitMessage({ type: 'audio', data: btoa(binary) });

      expect(MockAudioContext.instances.length).toBe(1);
      expect(MockAudioContext.instances[0].createdSources.length).toBe(1);
      expect(MockAudioContext.instances[0].createdSources[0].start).toHaveBeenCalled();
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

    it('transitions to disconnected and stops recording on socket close', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete' });
      await p;

      ws.close();
      expect(service.connectionState()).toBe('disconnected');
      expect(service.isRecording()).toBeFalse();
    });
  });

  describe('sendText and disconnect', () => {
    it('ignores sendText when socket is null or not open', () => {
      expect(() => service.sendText('hello')).not.toThrow();
      expect(service.transcript()).toEqual([]);
    });

    it('sends text frame and appends transcript entry when open', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete' });
      await p;

      service.sendText('How did you get 4?');
      expect(JSON.parse(ws.sent[1])).toEqual({ type: 'text', content: 'How did you get 4?' });
      expect(service.transcript()[0].text).toBe('How did you get 4?');

      service.disconnect();
      expect(JSON.parse(ws.sent[2])).toEqual({ type: 'end' });
      expect(ws.closed).toBeTrue();
      expect(service.connectionState()).toBe('disconnected');
    });
  });

  describe('generateSummaryFeedback', () => {
    it('POSTs filtered transcript with Bearer token and returns feedback', async () => {
      localStorage.setItem('token', 'fb-tok');
      service.transcript.set([
        { role: 'user', text: 'Hello class', timestamp: new Date() },
        { role: 'agent', text: '   ', timestamp: new Date() },
        { role: 'agent', text: 'Hi teacher', timestamp: new Date() },
      ]);

      const fetchSpy = spyOn(window, 'fetch').and.resolveTo(
        new Response(JSON.stringify({ summary_feedback: 'Great lesson!' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );

      const result = await service.generateSummaryFeedback(3);
      expect(result).toBe('Great lesson!');

      const [url, init] = fetchSpy.calls.mostRecent().args;
      expect(String(url)).toContain('/api/v1/gemini-live/summary-feedback');
      expect((init?.headers as Record<string, string>)['Authorization']).toBe('Bearer fb-tok');
      expect(JSON.parse(String(init?.body))).toEqual({
        scenario_id: 3,
        transcript: [
          { role: 'user', text: 'Hello class' },
          { role: 'agent', text: 'Hi teacher' },
        ],
      });
    });

    it('throws when summary feedback response is not ok', async () => {
      spyOn(window, 'fetch').and.resolveTo(new Response('error', { status: 500 }));
      await expectAsync(service.generateSummaryFeedback(3)).toBeRejectedWithError(
        'Feedback request failed: 500',
      );
    });
  });

  describe('startRecording', () => {
    it('captures microphone stream, wires AudioWorkletNode, and streams PCM16 frames', async () => {
      localStorage.setItem('token', 'tok');
      const p = service.connect(1, 'agent-1');
      const ws = MockWebSocket.instances[0];
      ws.emitOpen();
      ws.emitMessage({ type: 'setup_complete' });
      await p;

      let workletOnMessage: ((ev: MessageEvent) => void) | null = null;
      const mockWorkletNode = {
        connect: jasmine.createSpy('connect'),
        disconnect: jasmine.createSpy('disconnect'),
        port: {
          set onmessage(fn: (ev: MessageEvent) => void) {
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
      let capturedProcessorName = '';
      (MockAudioContext.prototype as unknown as Record<string, unknown>)['sampleRate'] = 48000;
      (MockAudioContext.prototype as unknown as Record<string, unknown>)[
        'createMediaStreamSource'
      ] = () => mockSource;
      (MockAudioContext.prototype as unknown as Record<string, unknown>)['audioWorklet'] = {
        addModule: addModuleSpy,
      };
      (window as unknown as { AudioWorkletNode: unknown }).AudioWorkletNode = function (
        _ctx: AudioContext,
        name: string,
      ) {
        capturedProcessorName = name;
        return mockWorkletNode;
      };

      try {
        await service.startRecording();
        expect(service.isRecording()).toBeTrue();
        expect(addModuleSpy).toHaveBeenCalledOnceWith('/worklets/pcm-processor.js');
        expect(capturedProcessorName).toBe('pcm-processor');

        workletOnMessage!({ data: new Float32Array([0, 0.5, -0.5, 1, -1]) } as MessageEvent);
        const audioFrame = JSON.parse(ws.sent[ws.sent.length - 1]);
        expect(audioFrame.type).toBe('audio');
        expect(typeof audioFrame.data).toBe('string');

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

    it('sets error when microphone access is denied', async () => {
      const origMediaDevices = navigator.mediaDevices;
      Object.defineProperty(navigator, 'mediaDevices', {
        configurable: true,
        value: {
          getUserMedia: jasmine.createSpy('getUserMedia').and.rejectWith(new Error('denied')),
        },
      });
      try {
        await expectAsync(service.startRecording()).toBeRejectedWithError('denied');
        expect(service.error()).toBe('Microphone access denied');
      } finally {
        Object.defineProperty(navigator, 'mediaDevices', {
          configurable: true,
          value: origMediaDevices,
        });
      }
    });
  });
});
