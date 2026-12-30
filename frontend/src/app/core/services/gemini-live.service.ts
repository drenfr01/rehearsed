import { HttpClient } from '@angular/common/http';
import { DestroyRef, Injectable, inject, signal } from '@angular/core';
import {
  DEFAULT_PCM_SAMPLE_RATE,
  PcmAudioPlayerService,
} from '@core/services/pcm-audio-player.service';
import { Observable, Subscription, firstValueFrom } from 'rxjs';
import { environment } from '../../../environments/environment';
import { SummaryFeedbackResponse } from '../models/chat-graph.model';
import {
  CapturedSnapshot,
  WhiteboardConflictDetail,
  WhiteboardUpdateEventPayload,
} from '../models/whiteboard.model';
import { WhiteboardService } from './whiteboard.service';

export interface TranscriptEntry {
  role: 'user' | 'agent';
  text: string;
  timestamp: Date;
}

export type LiveConnectionState = 'disconnected' | 'connecting' | 'connected' | 'error';

type GeminiLiveServerMessage =
  | {
      type: 'setup_complete';
      run_id?: string;
      initial_prompt?: string;
      whiteboard_enabled?: boolean;
    }
  | { type: 'transcript_user'; text: string; is_final?: boolean }
  | { type: 'transcript_agent'; text: string; is_final?: boolean }
  | { type: 'interrupted' }
  | { type: 'turn_complete' }
  | ({ type: 'whiteboard_update' } & WhiteboardUpdateEventPayload)
  | ({ type: 'whiteboard_conflict' } & WhiteboardConflictDetail)
  | { type: 'resumption_update'; resumable: boolean }
  | { type: 'session_ended'; reason: string }
  | { type: 'error'; message: string; code?: string };

interface SessionSummaryFeedbackApiResponse {
  run_id: string;
  summary_feedback: SummaryFeedbackResponse | string;
}

interface UtteranceBuffer {
  committed: string;
  pending: string;
  hasActiveEntry: boolean;
}

@Injectable({
  providedIn: 'root',
})
export class GeminiLiveService {
  private readonly http = inject(HttpClient);
  private readonly pcmPlayer = inject(PcmAudioPlayerService);
  private readonly whiteboardService = inject(WhiteboardService);
  private readonly destroyRef = inject(DestroyRef);
  private ws: WebSocket | null = null;
  private activeConnectionSub: Subscription | null = null;
  private audioContext: AudioContext | null = null;
  private mediaStream: MediaStream | null = null;
  private audioWorkletNode: AudioWorkletNode | null = null;
  private sourceNode: MediaStreamAudioSourceNode | null = null;
  private whiteboardSyncTimer: ReturnType<typeof setTimeout> | null = null;
  private pendingSnapshotCapture: (() => CapturedSnapshot | null) | null = null;
  private consecutiveSpeechFrames = 0;

  private readonly SAMPLE_RATE_INPUT = 16000;
  private readonly SAMPLE_RATE_OUTPUT = DEFAULT_PCM_SAMPLE_RATE;
  private readonly UPLINK_CHUNK_MS = 30;
  private readonly SPEECH_FLUSH_RMS_THRESHOLD = 0.015;
  private readonly SPEECH_FLUSH_CONSECUTIVE_FRAMES = 2;

  private readonly _connectionState = signal<LiveConnectionState>('disconnected');
  private readonly _transcript = signal<TranscriptEntry[]>([]);
  private readonly _isRecording = signal(false);
  private readonly _error = signal<string>('');
  private readonly _runId = signal<string | null>(null);

  readonly connectionState = this._connectionState.asReadonly();
  readonly transcript = this._transcript.asReadonly();
  readonly isRecording = this._isRecording.asReadonly();
  readonly error = this._error.asReadonly();
  readonly runId = this._runId.asReadonly();

  private readonly utteranceBuffers: Record<'user' | 'agent', UtteranceBuffer> = {
    user: { committed: '', pending: '', hasActiveEntry: false },
    agent: { committed: '', pending: '', hasActiveEntry: false },
  };

  constructor() {
    this.destroyRef.onDestroy(() => this.disconnect());
  }

  async connect(scenarioId: number, agentId: string, runId?: string): Promise<void> {
    if (this.activeConnectionSub || this.ws) {
      this.disconnect();
    }
    this._connectionState.set('connecting');
    this._error.set('');
    this.resetAllUtterances();
    if (!runId) {
      this._transcript.set([]);
    }
    this._runId.set(runId ?? null);

    const token = localStorage.getItem('token');
    if (!token) {
      this._error.set('Not authenticated');
      this._connectionState.set('error');
      throw new Error('Not authenticated');
    }

    this.pcmPlayer.unlock(this.SAMPLE_RATE_OUTPUT);

    const wsBase = environment.baseUrl.replace(/^http/, 'ws');
    const wsUrl = `${wsBase}/api/v1/gemini-live/ws`;
    const setupPayload = JSON.stringify({
      type: 'setup',
      token,
      scenario_id: scenarioId,
      agent_id: agentId,
      ...(runId ? { run_id: runId } : {}),
    });

    return this.awaitSocketSetup(wsUrl, setupPayload);
  }

  private awaitSocketSetup(wsUrl: string, setupPayload: string): Promise<void> {
    return new Promise<void>((resolve, reject) => {
      let settled = false;
      const resolveOnce = (): void => {
        if (!settled) {
          settled = true;
          resolve();
        }
      };
      const rejectOnce = (err: Error): void => {
        if (!settled) {
          settled = true;
          reject(err);
        }
      };

      this.activeConnectionSub = this.openSocketStream(wsUrl, setupPayload).subscribe({
        next: (event) => this.handleIncomingFrame(event.data, resolveOnce),
        error: (err: unknown) => {
          const message = err instanceof Error ? err.message : 'WebSocket connection failed';
          this._error.set(message);
          this._connectionState.set('error');
          rejectOnce(new Error(message));
        },
        complete: () => {
          this.clearWhiteboardSyncTimer();
          this.stopRecording();
          this.pcmPlayer.stop();
          if (!settled) {
            const message = this._error() || 'WebSocket connection closed before setup completed';
            this._error.set(message);
            this._connectionState.set('error');
            rejectOnce(new Error(message));
            return;
          }
          if (this._connectionState() !== 'error') {
            this._connectionState.set('disconnected');
          }
        },
      });
    });
  }

  private openSocketStream(wsUrl: string, setupPayload: string): Observable<MessageEvent> {
    return new Observable<MessageEvent>((subscriber) => {
      const socket = new WebSocket(wsUrl);
      socket.binaryType = 'arraybuffer';
      this.ws = socket;

      socket.onopen = () => {
        socket.send(setupPayload);
      };
      socket.onmessage = (event: MessageEvent) => {
        subscriber.next(event);
      };
      socket.onerror = () => {
        subscriber.error(new Error('WebSocket connection failed'));
      };
      socket.onclose = () => {
        subscriber.complete();
      };

      return () => {
        socket.onopen = null;
        socket.onmessage = null;
        socket.onerror = null;
        socket.onclose = null;
        if (this.ws === socket) {
          this.ws = null;
        }
        this.closeSocketQuietly(socket);
      };
    });
  }

  private closeSocketQuietly(socket: WebSocket): void {
    try {
      if (socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'end' }));
      }
      socket.close();
    } catch {
      // Ignore errors when closing an already-closed socket.
    }
  }

  private handleIncomingFrame(data: unknown, setupResolve?: () => void): void {
    if (data instanceof ArrayBuffer) {
      this.pcmPlayer.enqueuePcmBytes(new Uint8Array(data), this.SAMPLE_RATE_OUTPUT);
      return;
    }
    if (typeof Blob !== 'undefined' && data instanceof Blob) {
      void data
        .arrayBuffer()
        .then((buf) =>
          this.pcmPlayer.enqueuePcmBytes(new Uint8Array(buf), this.SAMPLE_RATE_OUTPUT),
        );
      return;
    }
    if (typeof data !== 'string') {
      return;
    }
    try {
      const msg = JSON.parse(data) as GeminiLiveServerMessage;
      this.handleServerMessage(msg, setupResolve);
    } catch {
      this._error.set('Received malformed message from live server');
    }
  }

  private handleServerMessage(msg: GeminiLiveServerMessage, setupResolve?: () => void): void {
    switch (msg.type) {
      case 'setup_complete':
        if (msg.run_id) {
          this._runId.set(msg.run_id);
        }
        this._connectionState.set('connected');
        if (msg.initial_prompt) {
          this.appendTranscript('user', msg.initial_prompt);
        }
        setupResolve?.();
        break;

      case 'interrupted':
        this.pcmPlayer.stop();
        this.resetUtterance('agent');
        break;

      case 'transcript_user':
        this.applyTranscriptUpdate('user', msg.text, msg.is_final);
        break;

      case 'transcript_agent':
        this.applyTranscriptUpdate('agent', msg.text, msg.is_final);
        break;

      case 'turn_complete':
        this.resetAllUtterances();
        break;

      case 'whiteboard_update':
        this.whiteboardService.applyServerUpdate(msg);
        break;

      case 'whiteboard_conflict':
        this.whiteboardService.reconcileConflict(msg);
        break;

      case 'session_ended':
        this.stopRecording();
        this.pcmPlayer.stop();
        this._error.set(
          msg.reason === 'idle_timeout'
            ? 'Session ended due to inactivity'
            : 'Session reached maximum duration',
        );
        this._connectionState.set('disconnected');
        break;

      case 'resumption_update':
        break;

      case 'error':
        this._error.set(msg.message);
        break;
    }
  }

  private applyTranscriptUpdate(role: 'user' | 'agent', text: string, isFinal?: boolean): void {
    const buffer = this.utteranceBuffers[role];
    if (isFinal) {
      const trimmed = text.trim();
      if (trimmed) {
        buffer.committed = buffer.committed ? `${buffer.committed} ${trimmed}` : trimmed;
      }
      buffer.pending = '';
    } else {
      buffer.pending += text;
    }

    const combined = [buffer.committed, buffer.pending]
      .filter((part) => part.trim().length > 0)
      .join(' ')
      .trim();
    if (!combined) {
      return;
    }

    const entries = this._transcript();
    const last = entries[entries.length - 1];
    if (buffer.hasActiveEntry && last && last.role === role) {
      this._transcript.set([...entries.slice(0, -1), { ...last, text: combined }]);
    } else {
      this.appendTranscript(role, combined);
      buffer.hasActiveEntry = true;
    }
  }

  private resetUtterance(role: 'user' | 'agent'): void {
    this.utteranceBuffers[role] = { committed: '', pending: '', hasActiveEntry: false };
  }

  private resetAllUtterances(): void {
    this.resetUtterance('user');
    this.resetUtterance('agent');
  }

  private appendTranscript(role: 'user' | 'agent', text: string): void {
    this._transcript.set([...this._transcript(), { role, text, timestamp: new Date() }]);
  }

  async startRecording(): Promise<void> {
    if (this._isRecording()) return;

    try {
      this.mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
    } catch (err) {
      this.stopRecording();
      this._error.set('Microphone access denied');
      throw err;
    }

    try {
      this.audioContext = new AudioContext();
      const nativeSampleRate = this.audioContext.sampleRate;

      this.sourceNode = this.audioContext.createMediaStreamSource(this.mediaStream);
      await this.audioContext.audioWorklet.addModule(
        new URL('worklets/pcm-processor.js', document.baseURI).href,
      );

      this.audioWorkletNode = new AudioWorkletNode(this.audioContext, 'pcm-processor', {
        processorOptions: {
          nativeSampleRate,
          targetSampleRate: this.SAMPLE_RATE_INPUT,
          chunkMs: this.UPLINK_CHUNK_MS,
        },
      });
      this.audioWorkletNode.port.onmessage = (event: MessageEvent<Float32Array>) => {
        if (this.ws?.readyState === WebSocket.OPEN) {
          if (this.whiteboardSyncTimer !== null) {
            if (this.computeRms(event.data) >= this.SPEECH_FLUSH_RMS_THRESHOLD) {
              this.consecutiveSpeechFrames++;
              if (this.consecutiveSpeechFrames >= this.SPEECH_FLUSH_CONSECUTIVE_FRAMES) {
                this.flushWhiteboardSync();
              }
            } else {
              this.consecutiveSpeechFrames = 0;
            }
          }
          const int16 = this.float32ToInt16(event.data);
          this.ws.send(int16.buffer as ArrayBuffer);
        }
      };

      this.sourceNode.connect(this.audioWorkletNode);
      this.audioWorkletNode.connect(this.audioContext.destination);

      if (this.audioContext.state === 'suspended') {
        await this.audioContext.resume();
      }

      this.resetUtterance('user');
      this._isRecording.set(true);
    } catch (err) {
      this.stopRecording();
      const detail = err instanceof Error ? err.message : 'Unable to start audio capture';
      this._error.set(`Microphone error: ${detail}`);
      throw err;
    }
  }

  stopRecording(): void {
    if (this.audioWorkletNode) {
      this.audioWorkletNode.disconnect();
      this.audioWorkletNode = null;
    }
    if (this.sourceNode) {
      this.sourceNode.disconnect();
      this.sourceNode = null;
    }
    if (this.audioContext) {
      void this.audioContext.close();
      this.audioContext = null;
    }
    if (this.mediaStream) {
      this.mediaStream.getTracks().forEach((t) => t.stop());
      this.mediaStream = null;
    }
    this._isRecording.set(false);
  }

  scheduleWhiteboardSync(captureSnapshot: () => CapturedSnapshot | null, debounceMs = 1200): void {
    this.clearWhiteboardSyncTimer();
    this.pendingSnapshotCapture = captureSnapshot;
    this.whiteboardSyncTimer = setTimeout(() => this.flushWhiteboardSync(), debounceMs);
  }

  flushWhiteboardSync(): void {
    const capture = this.pendingSnapshotCapture;
    this.clearWhiteboardSyncTimer();
    if (this.ws?.readyState !== WebSocket.OPEN) {
      return;
    }
    const payload = this.whiteboardService.buildTurnPayload(capture ?? undefined);
    if (
      payload.board_diff.length === 0 &&
      !payload.freehand_changed &&
      !payload.focused_element_id
    ) {
      return;
    }
    this.ws.send(JSON.stringify({ type: 'whiteboard_update', ...payload }));
  }

  sendText(content: string): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      if (this.whiteboardSyncTimer !== null) {
        this.flushWhiteboardSync();
      }
      this.ws.send(JSON.stringify({ type: 'text', content }));
      this.resetUtterance('user');
      this.appendTranscript('user', content);
    }
  }

  disconnect(): void {
    this.clearWhiteboardSyncTimer();
    this.stopRecording();
    if (this.activeConnectionSub) {
      this.activeConnectionSub.unsubscribe();
      this.activeConnectionSub = null;
    } else if (this.ws) {
      const socket = this.ws;
      this.ws = null;
      this.closeSocketQuietly(socket);
    }
    this.pcmPlayer.stop();
    this._connectionState.set('disconnected');
  }

  async generateSummaryFeedback(): Promise<SummaryFeedbackResponse | string> {
    const runId = this._runId();
    if (!runId) {
      throw new Error('No active live simulation run');
    }
    const response = await firstValueFrom(
      this.http.post<SessionSummaryFeedbackApiResponse>(
        `${environment.baseUrl}/api/v1/sessions/${encodeURIComponent(runId)}/summary-feedback`,
        {},
      ),
    );
    return response.summary_feedback;
  }

  private clearWhiteboardSyncTimer(): void {
    if (this.whiteboardSyncTimer !== null) {
      clearTimeout(this.whiteboardSyncTimer);
      this.whiteboardSyncTimer = null;
    }
    this.pendingSnapshotCapture = null;
    this.consecutiveSpeechFrames = 0;
  }

  private computeRms(samples: Float32Array): number {
    if (samples.length === 0) return 0;
    let sumSq = 0;
    for (let i = 0; i < samples.length; i++) {
      sumSq += samples[i] * samples[i];
    }
    return Math.sqrt(sumSq / samples.length);
  }

  private float32ToInt16(float32: Float32Array): Int16Array {
    const int16 = new Int16Array(float32.length);
    for (let i = 0; i < float32.length; i++) {
      const s = Math.max(-1, Math.min(1, float32[i]));
      int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return int16;
  }
}
