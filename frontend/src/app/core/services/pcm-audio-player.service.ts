import { Injectable, InjectionToken, inject, signal } from '@angular/core';
import { base64ToUint8Array } from '@core/utils/base64.util';

export const DEFAULT_PCM_SAMPLE_RATE = 24000;
const INITIAL_SCHEDULE_LEAD_SECONDS = 0.02;

export const AUDIO_CONTEXT_FACTORY = new InjectionToken<(sampleRate: number) => AudioContext>(
  'AUDIO_CONTEXT_FACTORY',
  {
    providedIn: 'root',
    factory: () => (sampleRate: number) => {
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      return new AudioCtx({ sampleRate });
    },
  },
);

@Injectable({
  providedIn: 'root',
})
export class PcmAudioPlayerService {
  private readonly createAudioContext = inject(AUDIO_CONTEXT_FACTORY);
  private audioContext: AudioContext | null = null;
  private nextPlaybackTime = 0;
  private pendingByte: number | null = null;
  private readonly activeSources = new Set<AudioBufferSourceNode>();
  private readonly playing = signal(false);

  readonly isPlaying = this.playing.asReadonly();

  unlock(sampleRate = DEFAULT_PCM_SAMPLE_RATE): void {
    try {
      const ctx = this.ensureContext(sampleRate);
      if (ctx.state === 'suspended') {
        void ctx.resume();
      }
    } catch {
      // Ignore Web Audio unlock errors in restricted environments.
    }
  }

  enqueueBase64Pcm(base64Pcm: string, sampleRate = DEFAULT_PCM_SAMPLE_RATE): void {
    if (!base64Pcm) return;
    this.enqueuePcmBytes(base64ToUint8Array(base64Pcm), sampleRate);
  }

  enqueuePcmBytes(bytes: Uint8Array, sampleRate = DEFAULT_PCM_SAMPLE_RATE): void {
    if (bytes.byteLength === 0) return;
    const aligned = this.prependPendingByte(bytes);
    const evenLength = aligned.byteLength - (aligned.byteLength % 2);
    this.pendingByte = aligned.byteLength % 2 === 1 ? aligned[aligned.byteLength - 1] : null;
    if (evenLength < 2) return;

    const view = new DataView(aligned.buffer, aligned.byteOffset, evenLength);
    const sampleCount = evenLength / 2;
    const samples = new Float32Array(sampleCount);
    for (let i = 0; i < sampleCount; i++) {
      samples[i] = view.getInt16(i * 2, true) / 32768;
    }
    this.scheduleSamples(samples, sampleRate);
  }

  stop(): void {
    for (const source of this.activeSources) {
      try {
        source.onended = null;
        source.stop();
        source.disconnect();
      } catch {
        // Ignore already-stopped nodes.
      }
    }
    this.activeSources.clear();
    this.pendingByte = null;
    this.nextPlaybackTime = this.audioContext ? this.audioContext.currentTime : 0;
    this.playing.set(false);
  }

  dispose(): void {
    this.stop();
    if (this.audioContext && this.audioContext.state !== 'closed') {
      void this.audioContext.close();
    }
    this.audioContext = null;
    this.nextPlaybackTime = 0;
  }

  private prependPendingByte(bytes: Uint8Array): Uint8Array {
    if (this.pendingByte === null) {
      return bytes;
    }
    const merged = new Uint8Array(bytes.byteLength + 1);
    merged[0] = this.pendingByte;
    merged.set(bytes, 1);
    this.pendingByte = null;
    return merged;
  }

  private ensureContext(sampleRate: number): AudioContext {
    if (!this.audioContext || this.audioContext.state === 'closed') {
      this.audioContext = this.createAudioContext(sampleRate);
      this.nextPlaybackTime = this.audioContext.currentTime;
    }
    return this.audioContext;
  }

  private scheduleSamples(samples: Float32Array, sampleRate: number): void {
    const ctx = this.ensureContext(sampleRate);
    if (ctx.state === 'suspended') {
      void ctx.resume();
    }
    const buffer = ctx.createBuffer(1, samples.length, sampleRate);
    buffer.getChannelData(0).set(samples);

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    source.onended = () => {
      this.activeSources.delete(source);
      if (this.activeSources.size === 0) {
        this.playing.set(false);
      }
    };

    const startingFromIdle = this.activeSources.size === 0;
    const floorTime = startingFromIdle
      ? ctx.currentTime + INITIAL_SCHEDULE_LEAD_SECONDS
      : ctx.currentTime;
    const startAt = Math.max(this.nextPlaybackTime, floorTime);

    this.activeSources.add(source);
    this.playing.set(true);
    source.start(startAt);
    this.nextPlaybackTime = startAt + buffer.duration;
  }
}
