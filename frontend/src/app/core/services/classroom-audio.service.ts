import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';

const MAX_AUDIO_CACHE_ENTRIES = 20;

interface CachedAudio {
  base64: string;
  mimeType: string;
}

function base64ToBlob(base64: string, mimeType: string): Blob {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Blob([bytes], { type: mimeType });
}

@Injectable({
  providedIn: 'root',
})
export class ClassroomAudioService {
  private readonly destroyRef = inject(DestroyRef);

  private readonly cachedAudio = new Map<string, CachedAudio>();
  private readonly blobUrls = new Map<string, string>();
  private readonly _playingKey = signal<string | null>(null);
  private readonly _isRecording = signal(false);
  private readonly _recordedAudioUrl = signal<string | null>(null);
  private readonly _isPlayingRecorded = signal(false);

  private activeAudioElement: HTMLAudioElement | null = null;
  private recordedAudioElement: HTMLAudioElement | null = null;
  private mediaRecorder: MediaRecorder | null = null;
  private recordedChunks: Blob[] = [];
  private activeStream: MediaStream | null = null;

  readonly playingKey = this._playingKey.asReadonly();
  readonly isRecording = this._isRecording.asReadonly();
  readonly recordedAudioUrl = this._recordedAudioUrl.asReadonly();
  readonly isPlayingRecorded = this._isPlayingRecorded.asReadonly();
  readonly isPlaying = computed(() => this._playingKey() !== null);

  constructor() {
    this.destroyRef.onDestroy(() => this.disposeAll());
  }

  cacheAudio(key: string, base64: string, mimeType = 'audio/mpeg'): void {
    if (!key || !base64) return;
    if (this.cachedAudio.has(key)) {
      this.cachedAudio.delete(key);
    }
    this.cachedAudio.set(key, { base64, mimeType });
    while (this.cachedAudio.size > MAX_AUDIO_CACHE_ENTRIES) {
      const oldestKey = this.cachedAudio.keys().next().value;
      if (!oldestKey) break;
      this.cachedAudio.delete(oldestKey);
      this.revokeBlobUrl(oldestKey);
    }
  }

  hasAudio(key: string | undefined): boolean {
    return !!key && this.cachedAudio.has(key);
  }

  getAudioBase64(key: string): string | null {
    return this.cachedAudio.get(key)?.base64 ?? null;
  }

  togglePlay(key: string, fallbackBase64?: string): void {
    if (this._playingKey() === key && this.activeAudioElement) {
      this.stopPlayback();
      return;
    }

    const url = this.resolveBlobUrl(key, fallbackBase64);
    if (!url) return;

    this.stopPlayback();
    const audio = new Audio(url);
    audio.onended = () => {
      if (this._playingKey() === key) {
        this._playingKey.set(null);
      }
    };
    this.activeAudioElement = audio;
    this._playingKey.set(key);
    void audio.play().catch((err: unknown) => {
      console.warn('Audio playback failed:', err);
      if (this._playingKey() === key) {
        this._playingKey.set(null);
      }
    });
  }

  stopPlayback(): void {
    if (this.activeAudioElement) {
      this.activeAudioElement.pause();
      this.activeAudioElement.onended = null;
      this.activeAudioElement = null;
    }
    this._playingKey.set(null);
  }

  async startRecording(onComplete: (blob: Blob) => void): Promise<boolean> {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
        ? 'audio/webm;codecs=opus'
        : 'audio/webm';
      this.activeStream = stream;
      this.recordedChunks = [];
      this.mediaRecorder = new MediaRecorder(stream, { mimeType });

      this.mediaRecorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          this.recordedChunks.push(event.data);
        }
      };

      this.mediaRecorder.onstop = () => {
        this.releaseStream();
        if (this.recordedChunks.length > 0) {
          const blob = new Blob(this.recordedChunks, { type: mimeType });
          this.clearRecordedAudio();
          this._recordedAudioUrl.set(URL.createObjectURL(blob));
          onComplete(blob);
        }
      };

      this.mediaRecorder.start();
      this._isRecording.set(true);
      return true;
    } catch (error) {
      console.error('Failed to start recording:', error);
      this.releaseStream();
      return false;
    }
  }

  stopRecording(): void {
    if (this.mediaRecorder && this.mediaRecorder.state !== 'inactive') {
      this.mediaRecorder.stop();
    } else {
      this.releaseStream();
    }
    this._isRecording.set(false);
  }

  togglePlayRecorded(): void {
    const url = this._recordedAudioUrl();
    if (!url) return;

    if (this.recordedAudioElement && this._isPlayingRecorded()) {
      this.recordedAudioElement.pause();
      this._isPlayingRecorded.set(false);
      return;
    }

    if (!this.recordedAudioElement) {
      this.recordedAudioElement = new Audio(url);
      this.recordedAudioElement.onended = () => this._isPlayingRecorded.set(false);
    }

    void this.recordedAudioElement.play().catch(() => this._isPlayingRecorded.set(false));
    this._isPlayingRecorded.set(true);
  }

  clearRecordedAudio(): void {
    if (this.recordedAudioElement) {
      this.recordedAudioElement.pause();
      this.recordedAudioElement.onended = null;
      this.recordedAudioElement = null;
    }
    const url = this._recordedAudioUrl();
    if (url) {
      URL.revokeObjectURL(url);
    }
    this._recordedAudioUrl.set(null);
    this._isPlayingRecorded.set(false);
  }

  clearCache(): void {
    this.stopPlayback();
    this.clearRecordedAudio();
    for (const url of this.blobUrls.values()) {
      URL.revokeObjectURL(url);
    }
    this.blobUrls.clear();
    this.cachedAudio.clear();
  }

  disposeAll(): void {
    this.stopRecording();
    this.clearCache();
  }

  private resolveBlobUrl(key: string, fallbackBase64?: string): string | null {
    const existing = this.blobUrls.get(key);
    if (existing) return existing;

    const entry = this.cachedAudio.get(key);
    const base64 = entry?.base64 ?? fallbackBase64;
    if (!base64) return null;

    const url = URL.createObjectURL(base64ToBlob(base64, entry?.mimeType ?? 'audio/mpeg'));
    this.blobUrls.set(key, url);
    return url;
  }

  private revokeBlobUrl(key: string): void {
    const url = this.blobUrls.get(key);
    if (url) {
      URL.revokeObjectURL(url);
      this.blobUrls.delete(key);
    }
  }

  private releaseStream(): void {
    if (this.activeStream) {
      this.activeStream.getTracks().forEach((track) => track.stop());
      this.activeStream = null;
    }
  }
}
