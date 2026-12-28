import { HttpClient } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { environment } from '../../../environments/environment';
import { SummaryFeedbackResponse } from '../models/chat-graph.model';
import {
  CapturedSnapshot,
  WhiteboardConflictDetail,
  WhiteboardUpdateEventPayload,
} from '../models/whiteboard.model';
import { PcmAudioPlayerService } from './pcm-audio-player.service';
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
  | { type: 'audio'; data: string }
  | { type: 'transcript_user'; text: string }
  | { type: 'transcript_agent'; text: string }
  | { type: 'interrupted' }
  | { type: 'turn_complete' }
  | ({ type: 'whiteboard_update' } & WhiteboardUpdateEventPayload)
  | ({ type: 'whiteboard_conflict' } & WhiteboardConflictDetail)
  | { type: 'resumption_update'; resumable: boolean }
  | { type: 'go_away'; time_left: string }
  | { type: 'session_ended'; reason: string }
  | { type: 'error'; message: string; code?: string };

interface SessionSummaryFeedbackApiResponse {
  run_id: string;
  summary_feedback: SummaryFeedbackResponse | string;
}

@Injectable({
  providedIn: 'root',
})
export class GeminiLiveService {
  private readonly http = inject(HttpClient);
  private readonly pcmPlayer = inject(PcmAudioPlayerService);
  private readonly whiteboardService = inject(WhiteboardService);
  private ws: WebSocket | null = null;
  private audioContext: AudioContext | null = null;
  private mediaStream: MediaStream | null = null;
  private audioWorkletNode: AudioWorkletNode | null = null;
  private sourceNode: MediaStreamAudioSourceNode | null = null;
  private whiteboardSyncTimer: ReturnType<typeof setTimeout> | null = null;
  private pendingSnapshotCapture: (() => CapturedSnapshot | null) | null = null;

  private readonly SAMPLE_RATE_INPUT = 16000;
  private readonly SAMPLE_RATE_OUTPUT = 24000;
  private readonly NATIVE_SAMPLE_RATE = 48000;
  private readonly UPLINK_CHUNK_MS = 30;
  private readonly SPEECH_FLUSH_RMS_THRESHOLD = 0.015;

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

  private currentUserUtterance = '';
  private currentAgentUtterance = '';

  async connect(scenarioId: number, agentId: string, runId?: string): Promise<void> {
    this._connectionState.set('connecting');
    this._error.set('');
    this._transcript.set([]);
    this._runId.set(runId ?? null);

    const token = localStorage.getItem('token');
    if (!token) {
      this._error.set('Not authenticated');
      this._connectionState.set('error');
      return;
    }

    this.pcmPlayer.unlock(this.SAMPLE_RATE_OUTPUT);

    const wsBase = environment.baseUrl.replace(/^http/, 'ws');
    const wsUrl = `${wsBase}/api/v1/gemini-live/ws`;

    return new Promise<void>((resolve, reject) => {
      const socket = new WebSocket(wsUrl);
      socket.binaryType = 'arraybuffer';
      this.ws = socket;

      socket.onopen = () => {
        socket.send(
          JSON.stringify({
            type: 'setup',
            token,
            scenario_id: scenarioId,
            agent_id: agentId,
            ...(runId ? { run_id: runId } : {}),
          }),
        );
      };

      socket.onmessage = (event: MessageEvent) => {
        this.handleIncomingFrame(event.data, resolve);
      };

      socket.onerror = () => {
        this._error.set('WebSocket connection failed');
        this._connectionState.set('error');
        reject(new Error('WebSocket connection failed'));
      };

      socket.onclose = () => {
        this.clearWhiteboardSyncTimer();
        this.stopRecording();
        this.pcmPlayer.stop();
        if (this._connectionState() !== 'error') {
          this._connectionState.set('disconnected');
        }
      };
    });
  }

  private handleIncomingFrame(data: unknown, setupResolve?: (value: void) => void): void {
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

  private handleServerMessage(
    msg: GeminiLiveServerMessage,
    setupResolve?: (value: void) => void,
  ): void {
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

      case 'audio':
        this.pcmPlayer.enqueueBase64Pcm(msg.data, this.SAMPLE_RATE_OUTPUT);
        break;

      case 'interrupted':
        this.pcmPlayer.stop();
        this.currentAgentUtterance = '';
        break;

      case 'transcript_user':
        this.currentUserUtterance += msg.text;
        this.flushUserUtterance();
        break;

      case 'transcript_agent':
        this.currentAgentUtterance += msg.text;
        this.flushAgentUtterance();
        break;

      case 'turn_complete':
        this.flushAgentUtterance();
        this.currentAgentUtterance = '';
        this.currentUserUtterance = '';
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
      case 'go_away':
        break;

      case 'error':
        this._error.set(msg.message);
        break;
    }
  }

  private flushUserUtterance(): void {
    const text = this.currentUserUtterance.trim();
    if (!text) return;

    const entries = this._transcript();
    const last = entries[entries.length - 1];
    if (last && last.role === 'user') {
      this._transcript.set([...entries.slice(0, -1), { ...last, text }]);
    } else {
      this.appendTranscript('user', text);
    }
  }

  private flushAgentUtterance(): void {
    const text = this.currentAgentUtterance.trim();
    if (!text) return;

    const entries = this._transcript();
    const last = entries[entries.length - 1];
    if (last && last.role === 'agent') {
      this._transcript.set([...entries.slice(0, -1), { ...last, text }]);
    } else {
      this.appendTranscript('agent', text);
    }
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
        },
      });

      this.audioContext = new AudioContext({ sampleRate: this.NATIVE_SAMPLE_RATE });
      const nativeSampleRate = this.audioContext.sampleRate;

      this.sourceNode = this.audioContext.createMediaStreamSource(this.mediaStream);
      await this.audioContext.audioWorklet.addModule('/worklets/pcm-processor.js');

      this.audioWorkletNode = new AudioWorkletNode(this.audioContext, 'pcm-processor', {
        processorOptions: {
          nativeSampleRate,
          targetSampleRate: this.SAMPLE_RATE_INPUT,
          chunkMs: this.UPLINK_CHUNK_MS,
        },
      });
      this.audioWorkletNode.port.onmessage = (event: MessageEvent<Float32Array>) => {
        if (this.ws?.readyState === WebSocket.OPEN) {
          if (
            this.whiteboardSyncTimer !== null &&
            this.computeRms(event.data) >= this.SPEECH_FLUSH_RMS_THRESHOLD
          ) {
            this.flushWhiteboardSync();
          }
          const int16 = this.float32ToInt16(event.data);
          this.ws.send(int16.buffer as ArrayBuffer);
        }
      };

      this.sourceNode.connect(this.audioWorkletNode);
      this.audioWorkletNode.connect(this.audioContext.destination);

      this.currentUserUtterance = '';
      this._isRecording.set(true);
    } catch (err) {
      this._error.set('Microphone access denied');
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
      this.appendTranscript('user', content);
    }
  }

  disconnect(): void {
    this.clearWhiteboardSyncTimer();
    this.stopRecording();
    if (this.ws) {
      try {
        this.ws.send(JSON.stringify({ type: 'end' }));
      } catch {
        // ignore if already closed
      }
      this.ws.close();
      this.ws = null;
    }
    this.pcmPlayer.dispose();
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
