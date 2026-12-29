import { Injectable, inject, signal } from '@angular/core';
import {
  DEFAULT_PCM_SAMPLE_RATE,
  PcmAudioPlayerService,
} from '@core/services/pcm-audio-player.service';
import { uint8ArrayToBase64 } from '@core/utils/base64.util';
import { environment } from '../../../environments/environment';
import { SummaryFeedbackResponse } from '../models/chat-graph.model';

export interface TranscriptEntry {
  role: 'user' | 'agent';
  text: string;
  timestamp: Date;
}

type ConnectionState = 'disconnected' | 'connecting' | 'connected' | 'error';

type GeminiLiveServerMessage =
  | { type: 'setup_complete'; initial_prompt?: string }
  | { type: 'audio'; data: string }
  | { type: 'transcript_user'; text: string }
  | { type: 'transcript_agent'; text: string }
  | { type: 'turn_complete' }
  | { type: 'error'; message: string };

@Injectable({
  providedIn: 'root',
})
export class GeminiLiveService {
  private readonly pcmPlayer = inject(PcmAudioPlayerService);
  private ws: WebSocket | null = null;
  private audioContext: AudioContext | null = null;
  private mediaStream: MediaStream | null = null;
  private audioWorkletNode: AudioWorkletNode | null = null;
  private sourceNode: MediaStreamAudioSourceNode | null = null;

  private readonly SAMPLE_RATE_INPUT = 16000;
  private readonly SAMPLE_RATE_OUTPUT = DEFAULT_PCM_SAMPLE_RATE;
  private readonly NATIVE_SAMPLE_RATE = 48000;

  readonly connectionState = signal<ConnectionState>('disconnected');
  readonly transcript = signal<TranscriptEntry[]>([]);
  readonly isRecording = signal(false);
  readonly error = signal<string>('');

  private currentUserUtterance = '';
  private currentAgentUtterance = '';

  async connect(scenarioId: number, agentId: string): Promise<void> {
    this.connectionState.set('connecting');
    this.error.set('');
    this.transcript.set([]);

    const token = localStorage.getItem('token');
    if (!token) {
      this.error.set('Not authenticated');
      this.connectionState.set('error');
      return;
    }

    const wsBase = environment.baseUrl.replace(/^http/, 'ws');
    const wsUrl = `${wsBase}/api/v1/gemini-live/ws?token=${encodeURIComponent(token)}`;

    return new Promise<void>((resolve, reject) => {
      this.ws = new WebSocket(wsUrl);

      this.ws.onopen = () => {
        this.ws!.send(
          JSON.stringify({
            type: 'setup',
            scenario_id: scenarioId,
            agent_id: agentId,
          }),
        );
      };

      this.ws.onmessage = (event) => {
        const msg = JSON.parse(event.data);
        this.handleServerMessage(msg, resolve);
      };

      this.ws.onerror = () => {
        this.error.set('WebSocket connection failed');
        this.connectionState.set('error');
        reject(new Error('WebSocket connection failed'));
      };

      this.ws.onclose = () => {
        this.stopRecording();
        this.connectionState.set('disconnected');
      };
    });
  }

  private handleServerMessage(msg: GeminiLiveServerMessage, setupResolve?: (value: void) => void) {
    switch (msg.type) {
      case 'setup_complete':
        this.connectionState.set('connected');
        if (msg.initial_prompt) {
          this.appendTranscript('user', msg.initial_prompt);
        }
        setupResolve?.();
        break;

      case 'audio':
        this.enqueueAudioPlayback(msg.data);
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

      case 'error':
        this.error.set(msg.message);
        break;
    }
  }

  private flushUserUtterance() {
    const text = this.currentUserUtterance.trim();
    if (!text) return;

    const entries = this.transcript();
    const last = entries[entries.length - 1];
    if (last && last.role === 'user') {
      this.transcript.set([...entries.slice(0, -1), { ...last, text }]);
    } else {
      this.appendTranscript('user', text);
    }
  }

  private flushAgentUtterance() {
    const text = this.currentAgentUtterance.trim();
    if (!text) return;

    const entries = this.transcript();
    const last = entries[entries.length - 1];
    if (last && last.role === 'agent') {
      this.transcript.set([...entries.slice(0, -1), { ...last, text }]);
    } else {
      this.appendTranscript('agent', text);
    }
  }

  private appendTranscript(role: 'user' | 'agent', text: string) {
    this.transcript.set([...this.transcript(), { role, text, timestamp: new Date() }]);
  }

  async startRecording(): Promise<void> {
    if (this.isRecording()) return;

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
      console.log(
        `[GeminiLive] AudioContext sample rate: ${nativeSampleRate}, target: ${this.SAMPLE_RATE_INPUT}`,
      );

      this.sourceNode = this.audioContext.createMediaStreamSource(this.mediaStream);

      await this.audioContext.audioWorklet.addModule(
        new URL('worklets/pcm-processor.js', document.baseURI).href,
      );

      this.audioWorkletNode = new AudioWorkletNode(this.audioContext, 'pcm-processor', {
        processorOptions: {
          nativeSampleRate,
          targetSampleRate: this.SAMPLE_RATE_INPUT,
        },
      });
      this.audioWorkletNode.port.onmessage = (event: MessageEvent) => {
        if (this.ws?.readyState === WebSocket.OPEN) {
          const pcmData: Float32Array = event.data;
          const int16 = this.float32ToInt16(pcmData);
          const b64 = this.arrayBufferToBase64(int16.buffer as ArrayBuffer);
          this.ws.send(JSON.stringify({ type: 'audio', data: b64 }));
        }
      };

      this.sourceNode.connect(this.audioWorkletNode);
      this.audioWorkletNode.connect(this.audioContext.destination);

      this.currentUserUtterance = '';
      this.isRecording.set(true);
    } catch (err) {
      this.error.set('Microphone access denied');
      throw err;
    }
  }

  stopRecording() {
    if (this.audioWorkletNode) {
      this.audioWorkletNode.disconnect();
      this.audioWorkletNode = null;
    }
    if (this.sourceNode) {
      this.sourceNode.disconnect();
      this.sourceNode = null;
    }
    if (this.audioContext) {
      this.audioContext.close();
      this.audioContext = null;
    }
    if (this.mediaStream) {
      this.mediaStream.getTracks().forEach((t) => t.stop());
      this.mediaStream = null;
    }
    this.isRecording.set(false);
  }

  sendText(content: string) {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: 'text', content }));
      this.appendTranscript('user', content);
    }
  }

  disconnect() {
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
    this.pcmPlayer.stop();
    this.connectionState.set('disconnected');
  }

  async generateSummaryFeedback(scenarioId: number): Promise<SummaryFeedbackResponse | string> {
    const token = localStorage.getItem('token');
    const transcriptMessages = this.transcript()
      .filter((e) => e.text.trim())
      .map((e) => ({ role: e.role, text: e.text }));

    const res = await fetch(`${environment.baseUrl}/api/v1/gemini-live/summary-feedback`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({
        scenario_id: scenarioId,
        transcript: transcriptMessages,
      }),
    });

    if (!res.ok) {
      throw new Error(`Feedback request failed: ${res.status}`);
    }

    const data = await res.json();
    return data.summary_feedback;
  }

  private enqueueAudioPlayback(base64Pcm: string) {
    this.pcmPlayer.enqueueBase64Pcm(base64Pcm, this.SAMPLE_RATE_OUTPUT);
  }

  private float32ToInt16(float32: Float32Array): Int16Array {
    const int16 = new Int16Array(float32.length);
    for (let i = 0; i < float32.length; i++) {
      const s = Math.max(-1, Math.min(1, float32[i]));
      int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return int16;
  }

  private arrayBufferToBase64(buffer: ArrayBuffer): string {
    return uint8ArrayToBase64(new Uint8Array(buffer));
  }
}
