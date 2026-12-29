import { TestBed } from '@angular/core/testing';
import { uint8ArrayToBase64 } from '@core/utils/base64.util';
import { AUDIO_CONTEXT_FACTORY, PcmAudioPlayerService } from './pcm-audio-player.service';

interface FakeSourceNode {
  buffer: AudioBuffer | null;
  samples: Float32Array;
  onended: (() => void) | null;
  connect: jasmine.Spy;
  start: jasmine.Spy;
  stop: jasmine.Spy;
  disconnect: jasmine.Spy;
}

class FakeAudioContext {
  state: AudioContextState = 'suspended';
  currentTime = 1.0;
  destination = {} as AudioDestinationNode;
  sources: FakeSourceNode[] = [];

  resume = jasmine.createSpy('resume').and.callFake(async () => {
    this.state = 'running';
  });
  close = jasmine.createSpy('close').and.callFake(async () => {
    this.state = 'closed';
  });

  createBuffer(_channels: number, length: number, sampleRate: number): AudioBuffer {
    const channelData = new Float32Array(length);
    return {
      duration: length / sampleRate,
      getChannelData: () => channelData,
    } as unknown as AudioBuffer;
  }

  createBufferSource(): AudioBufferSourceNode {
    const node: FakeSourceNode = {
      buffer: null,
      samples: new Float32Array(0),
      onended: null,
      connect: jasmine.createSpy('connect'),
      start: jasmine.createSpy('start'),
      stop: jasmine.createSpy('stop'),
      disconnect: jasmine.createSpy('disconnect'),
    };
    this.sources.push(node);
    return node as unknown as AudioBufferSourceNode;
  }
}

describe('PcmAudioPlayerService', () => {
  let service: PcmAudioPlayerService;
  let contexts: FakeAudioContext[];

  beforeEach(() => {
    contexts = [];
    TestBed.configureTestingModule({
      providers: [
        {
          provide: AUDIO_CONTEXT_FACTORY,
          useValue: () => {
            const ctx = new FakeAudioContext();
            contexts.push(ctx);
            return ctx as unknown as AudioContext;
          },
        },
      ],
    });
    service = TestBed.inject(PcmAudioPlayerService);
  });

  afterEach(() => {
    service.dispose();
  });

  it('unlocks a suspended AudioContext synchronously', () => {
    service.unlock(24000);
    expect(contexts.length).toBe(1);
    expect(contexts[0].resume).toHaveBeenCalledTimes(1);
  });

  it('schedules gapless Int16 PCM chunks sequentially and resumes suspended context', () => {
    const samples = new Int16Array([0, 16384, -16384, 32767]);
    const bytes = new Uint8Array(samples.buffer);
    const b64 = uint8ArrayToBase64(bytes);

    service.enqueueBase64Pcm(b64, 24000);
    expect(contexts[0].resume).toHaveBeenCalledTimes(1);

    service.enqueuePcmBytes(bytes, 24000);
    expect(service.isPlaying()).toBeTrue();
    expect(contexts[0].sources.length).toBe(2);

    const firstStart = contexts[0].sources[0].start.calls.mostRecent().args[0] as number;
    const secondStart = contexts[0].sources[1].start.calls.mostRecent().args[0] as number;
    expect(firstStart).toBeCloseTo(1.02, 5);
    expect(secondStart).toBeGreaterThan(firstStart);

    contexts[0].sources[0].onended?.();
    expect(service.isPlaying()).toBeTrue();

    contexts[0].sources[1].onended?.();
    expect(service.isPlaying()).toBeFalse();
  });

  it('carries trailing odd bytes across chunks without corrupting Int16 alignment', () => {
    const expected = new Int16Array([0x0102, 0x0304, 0x0506]);
    const fullBytes = new Uint8Array(expected.buffer);

    service.enqueuePcmBytes(fullBytes.subarray(0, 3), 24000);
    service.enqueuePcmBytes(fullBytes.subarray(3, 6), 24000);

    expect(contexts[0].sources.length).toBe(2);
    const firstChunk = contexts[0].sources[0].buffer!.getChannelData(0);
    const secondChunk = contexts[0].sources[1].buffer!.getChannelData(0);
    expect(firstChunk.length).toBe(1);
    expect(secondChunk.length).toBe(2);
    expect(firstChunk[0]).toBeCloseTo(expected[0] / 32768, 5);
    expect(secondChunk[0]).toBeCloseTo(expected[1] / 32768, 5);
    expect(secondChunk[1]).toBeCloseTo(expected[2] / 32768, 5);
  });

  it('stops and disconnects all active sources on stop() for barge-in', () => {
    const bytes = new Uint8Array(new Int16Array([1000, 2000]).buffer);
    service.enqueuePcmBytes(bytes, 24000);
    service.enqueuePcmBytes(bytes, 24000);

    service.stop();

    for (const src of contexts[0].sources) {
      expect(src.stop).toHaveBeenCalledTimes(1);
      expect(src.disconnect).toHaveBeenCalledTimes(1);
    }
    expect(service.isPlaying()).toBeFalse();
  });

  it('closes the AudioContext on dispose()', () => {
    service.unlock(24000);
    service.dispose();
    expect(contexts[0].close).toHaveBeenCalledTimes(1);
  });
});
