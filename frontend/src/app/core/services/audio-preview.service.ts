import { DestroyRef, Injectable, InjectionToken, inject, signal } from '@angular/core';
import { base64ToUint8Array } from '@core/utils/base64.util';

export const AUDIO_ELEMENT_FACTORY = new InjectionToken<() => HTMLAudioElement>(
  'AUDIO_ELEMENT_FACTORY',
  {
    providedIn: 'root',
    factory: () => () => new Audio(),
  },
);

@Injectable({
  providedIn: 'root',
})
export class AudioPreviewService {
  private readonly createAudioElement = inject(AUDIO_ELEMENT_FACTORY);
  private readonly destroyRef = inject(DestroyRef);

  private activeAudio: HTMLAudioElement | null = null;
  private activeObjectUrl: string | null = null;
  private readonly _playingKey = signal<string | null>(null);

  readonly playingKey = this._playingKey.asReadonly();

  constructor() {
    this.destroyRef.onDestroy(() => this.stop());
  }

  /** Play base64-encoded audio (e.g. WAV) under a tracking key, stopping any prior playback. */
  playBase64Audio(key: string, base64Audio: string, mimeType = 'audio/wav'): void {
    this.stop();
    if (!base64Audio) return;

    const bytes = base64ToUint8Array(base64Audio);
    const copy = new Uint8Array(bytes.byteLength);
    copy.set(bytes);
    const blob = new Blob([copy], { type: mimeType });
    const objectUrl = URL.createObjectURL(blob);

    const audio = this.createAudioElement();
    audio.src = objectUrl;
    audio.onended = () => this.clearPlayback(audio, objectUrl);
    audio.onerror = () => this.clearPlayback(audio, objectUrl);

    this.activeAudio = audio;
    this.activeObjectUrl = objectUrl;
    this._playingKey.set(key);

    void Promise.resolve(audio.play()).catch(() => this.clearPlayback(audio, objectUrl));
  }

  /** Stop active preview audio and release any associated Blob URL. */
  stop(): void {
    if (this.activeAudio) {
      this.activeAudio.onended = null;
      this.activeAudio.onerror = null;
      this.activeAudio.pause();
      this.activeAudio = null;
    }
    if (this.activeObjectUrl) {
      URL.revokeObjectURL(this.activeObjectUrl);
      this.activeObjectUrl = null;
    }
    this._playingKey.set(null);
  }

  private clearPlayback(audio: HTMLAudioElement, objectUrl: string): void {
    if (this.activeAudio === audio) {
      this.activeAudio = null;
    }
    if (this.activeObjectUrl === objectUrl) {
      URL.revokeObjectURL(objectUrl);
      this.activeObjectUrl = null;
      this._playingKey.set(null);
    }
  }
}
