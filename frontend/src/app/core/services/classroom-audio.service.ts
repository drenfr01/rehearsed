import { DestroyRef, Injectable, computed, inject, signal } from '@angular/core';
import {
  DEFAULT_PCM_SAMPLE_RATE,
  PcmAudioPlayerService,
} from '@core/services/pcm-audio-player.service';
import { base64ToUint8Array, concatUint8Arrays } from '@core/utils/base64.util';

const MAX_AUDIO_CACHE_ENTRIES = 20;

interface CachedMp3Audio {
  kind: 'mp3';
  base64: string;
  mimeType: string;
}

interface CachedPcmAudio {
  kind: 'pcm';
  pcm: Uint8Array;
  sampleRate: number;
}

type CachedAudio = CachedMp3Audio | CachedPcmAudio;

interface PendingPcmBuffer {
  sampleRate: number;
  chunks: Uint8Array[];
}

@Injectable({
  providedIn: 'root',
})
export class ClassroomAudioService {
  private readonly destroyRef = inject(DestroyRef);
  private readonly pcmPlayer = inject(PcmAudioPlayerService);

  private readonly cachedAudio = new Map<string, CachedAudio>();
  private readonly pendingPcm = new Map<string, PendingPcmBuffer>();
  private readonly blobUrls = new Map<string, string>();
  private readonly _activeReplayKey = signal<string | null>(null);
  private readonly _activeKind = signal<'mp3' | 'pcm' | null>(null);
  private readonly _isRecording = signal(false);
  private readonly _recordedAudioUrl = signal<string | null>(null);
  private readonly _isPlayingRecorded = signal(false);

  private activeAudioElement: HTMLAudioElement | null = null;
  private recordedAudioElement: HTMLAudioElement | null = null;
  private mediaRecorder: MediaRecorder | null = null;
  private recordedChunks: Blob[] = [];
  private activeStream: MediaStream | null = null;

  readonly isRecording = this._isRecording.asReadonly();
  readonly recordedAudioUrl = this._recordedAudioUrl.asReadonly();
  readonly isPlayingRecorded = this._isPlayingRecorded.asReadonly();
  readonly playingKey = computed<string | null>(() => {
    const key = this._activeReplayKey();
    if (!key) return null;
    if (this._activeKind() === 'pcm' && !this.pcmPlayer.isPlaying()) {
      return null;
    }
    return key;
  });
  readonly isPlaying = computed(() => this.playingKey() !== null);

  constructor() {
    this.destroyRef.onDestroy(() => this.disposeAll());
  }

  unlockPlayback(sampleRate = DEFAULT_PCM_SAMPLE_RATE): void {
    this.pcmPlayer.unlock(sampleRate);
  }

  cacheAudio(key: string, base64: string, mimeType = 'audio/mpeg'): void {
    if (!key || !base64) return;
    this.setCacheEntry(key, { kind: 'mp3', base64, mimeType });
  }

  appendPcmChunk(turnId: string, bytes: Uint8Array, sampleRate = DEFAULT_PCM_SAMPLE_RATE): void {
    if (!turnId || bytes.byteLength === 0) return;
    this.pcmPlayer.enqueuePcmBytes(bytes, sampleRate);
    let pending = this.pendingPcm.get(turnId);
    if (!pending) {
      pending = { sampleRate, chunks: [] };
      this.pendingPcm.set(turnId, pending);
    }
    pending.chunks.push(bytes);
  }

  commitPcmChunks(turnId: string): boolean {
    const pending = this.pendingPcm.get(turnId);
    if (!pending || pending.chunks.length === 0) {
      this.pendingPcm.delete(turnId);
      return false;
    }
    // Single O(N) merge once per turn instead of O(N^2) merging + base64 encoding per chunk.
    const merged = concatUint8Arrays(pending.chunks);
    this.pendingPcm.delete(turnId);
    this.setCacheEntry(turnId, { kind: 'pcm', pcm: merged, sampleRate: pending.sampleRate });
    return true;
  }

  discardPendingPcm(turnId: string): void {
    this.pendingPcm.delete(turnId);
  }

  hasAudio(key: string | undefined): boolean {
    return !!key && this.cachedAudio.has(key);
  }

  togglePlay(key: string, fallbackBase64?: string): void {
    if (this.playingKey() === key) {
      this.stopPlayback();
      return;
    }

    this.unlockPlayback();
    this.stopPlayback();

    const entry = this.cachedAudio.get(key);
    if (entry?.kind === 'pcm') {
      this._activeKind.set('pcm');
      this._activeReplayKey.set(key);
      this.pcmPlayer.enqueuePcmBytes(entry.pcm, entry.sampleRate);
      return;
    }

    const url = this.resolveMp3BlobUrl(key, entry?.base64 ?? fallbackBase64, entry?.mimeType);
    if (!url) return;

    const audio = new Audio(url);
    audio.onended = () => {
      if (this._activeReplayKey() === key) {
        this._activeReplayKey.set(null);
        this._activeKind.set(null);
      }
    };
    this.activeAudioElement = audio;
    this._activeKind.set('mp3');
    this._activeReplayKey.set(key);
    void audio.play().catch((err: unknown) => {
      console.warn('Audio playback failed:', err);
      if (this._activeReplayKey() === key) {
        this._activeReplayKey.set(null);
        this._activeKind.set(null);
      }
    });
  }

  stopPlayback(): void {
    this.pcmPlayer.stop();
    if (this.activeAudioElement) {
      this.activeAudioElement.pause();
      this.activeAudioElement.onended = null;
      this.activeAudioElement = null;
    }
    this._activeReplayKey.set(null);
    this._activeKind.set(null);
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
    this.pendingPcm.clear();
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

  private setCacheEntry(key: string, entry: CachedAudio): void {
    if (this.cachedAudio.has(key)) {
      this.cachedAudio.delete(key);
    }
    this.cachedAudio.set(key, entry);
    while (this.cachedAudio.size > MAX_AUDIO_CACHE_ENTRIES) {
      const oldestKey = this.cachedAudio.keys().next().value;
      if (!oldestKey) break;
      this.cachedAudio.delete(oldestKey);
      this.revokeBlobUrl(oldestKey);
    }
  }

  private resolveMp3BlobUrl(
    key: string,
    base64: string | undefined,
    mimeType = 'audio/mpeg',
  ): string | null {
    const existing = this.blobUrls.get(key);
    if (existing) return existing;
    if (!base64) return null;

    const bytes = base64ToUint8Array(base64);
    const url = URL.createObjectURL(
      new Blob(
        [bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer],
        {
          type: mimeType,
        },
      ),
    );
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
