import {
  Component,
  DestroyRef,
  inject,
  signal,
  computed,
  effect,
  viewChild,
  OnInit,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { finalize } from 'rxjs';
import { ChatGraphService } from '../../core/services/chat-graph.service';
import {
  DEFAULT_PCM_SAMPLE_RATE,
  PcmAudioPlayerService,
} from '../../core/services/pcm-audio-player.service';
import { ScenarioService } from '../../core/services/scenario.service';
import { SseClient } from '../../core/services/sse-client.service';
import { WhiteboardService } from '../../core/services/whiteboard.service';
import { Agent } from '../../core/models/agent.model';
import { WhiteboardComponent } from '../../shared/whiteboard/whiteboard.component';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatDialog } from '@angular/material/dialog';
import { NgClass } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { ClassroomStatus } from './classroom-status/classroom-status';
import { ScenarioFeedbackDialog } from './scenario-feedback-dialog/scenario-feedback-dialog';
import { gcsUriToHttpUrl } from '../../core/utils/gcs-uri.util';

const AGENT_COLOR_CLASSES: Record<string, string> = {
  teal: 'agent-teal',
  'light purple': 'agent-light-purple',
  'dark purple': 'agent-dark-purple',
  mustard: 'agent-mustard',
  'light blue': 'agent-light-blue',
  coral: 'agent-coral',
};

@Component({
  selector: 'app-classroom',
  imports: [
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatButtonModule,
    MatIconModule,
    MatSlideToggleModule,
    MatTooltipModule,
    NgClass,
    FormsModule,
    ClassroomStatus,
    WhiteboardComponent,
  ],
  templateUrl: './classroom.html',
  styleUrl: './classroom.css',
})
export class Classroom implements OnInit {
  private readonly chatGraphService = inject(ChatGraphService);
  private readonly scenarioService = inject(ScenarioService);
  private readonly sseClient = inject(SseClient);
  private readonly pcmPlayer = inject(PcmAudioPlayerService);
  private readonly whiteboardService = inject(WhiteboardService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly dialog = inject(MatDialog);
  private readonly whiteboardRef = viewChild(WhiteboardComponent);
  private lastLoadedBoardRunId: string | null = null;

  protected readonly isLoading = signal(false);
  protected readonly error = signal<string>('');
  protected readonly userInput = signal<string>('');

  private readonly agentColorMap = signal<Map<string, string>>(new Map());
  private readonly agentMap = signal<Map<string, Agent>>(new Map());

  protected readonly playingMessageIndex = signal<number | null>(null);
  protected readonly isPlaying = signal<boolean>(false);
  private audioElement: HTMLAudioElement | null = null;
  private readonly loadedAudioUrls = new Map<number, string>();

  protected readonly isRecording = signal<boolean>(false);
  private mediaRecorder: MediaRecorder | null = null;
  private recordedChunks: Blob[] = [];

  protected readonly recordedAudioUrl = signal<string | null>(null);
  protected readonly isPlayingRecordedAudio = signal<boolean>(false);
  private recordedAudioElement: HTMLAudioElement | null = null;

  protected readonly messages = this.chatGraphService.loadedGraphMessages;
  protected readonly inlineFeedback = this.chatGraphService.loadedInlineFeedback;
  protected readonly feedbackStatus = this.chatGraphService.loadedFeedbackStatus;
  protected readonly transcribedText = this.chatGraphService.loadedTranscribedText;
  protected readonly warnings = this.chatGraphService.loadedWarnings;
  protected readonly isStreaming = this.chatGraphService.loadedIsStreaming;
  protected readonly activeRunId = this.chatGraphService.loadedActiveRunId;

  protected readonly whiteboardEnabled = computed(() =>
    Boolean(this.scenarioService.loadedCurrentScenario()?.whiteboard_enabled),
  );
  protected readonly inlineFeedbackEnabled = computed(
    () => this.scenarioService.loadedCurrentScenario()?.in_the_moment_feedback_enabled !== false,
  );
  protected readonly studentColorMap = computed<ReadonlyMap<string, string>>(() => {
    const map = new Map<string, string>();
    for (const agent of this.agentMap().values()) {
      if (agent.display_text_color) {
        map.set(agent.id, agent.display_text_color);
        map.set(agent.name, agent.display_text_color);
      }
    }
    return map;
  });

  protected readonly boardElements = this.whiteboardService.elements;
  protected readonly boardStrokes = this.whiteboardService.freehandStrokes;
  protected readonly boardFocusedId = this.whiteboardService.focusedElementId;
  protected readonly boardNarrator = this.whiteboardService.narratedBoard;
  protected readonly boardVersion = this.whiteboardService.boardVersion;
  protected readonly boardCanUndo = this.whiteboardService.canUndo;
  protected readonly boardCanRedo = this.whiteboardService.canRedo;
  protected readonly boardConflictNotice = this.whiteboardService.conflictNotice;

  constructor() {
    effect(() => {
      const runId = this.activeRunId();
      if (this.whiteboardEnabled() && runId && runId !== this.lastLoadedBoardRunId) {
        this.lastLoadedBoardRunId = runId;
        this.whiteboardService
          .loadState(runId)
          .pipe(takeUntilDestroyed(this.destroyRef))
          .subscribe({
            error: (err: unknown) => {
              console.warn('Failed to restore whiteboard state:', err);
            },
          });
      }
    });

    this.destroyRef.onDestroy(() => {
      this.cleanupAllAudio();
      this.cleanupRecordedAudio();
      this.stopRecording();
    });
  }

  ngOnInit(): void {
    this.loadAgentColors();
  }

  private loadAgentColors(): void {
    const currentScenario = this.scenarioService.loadedCurrentScenario();
    if (!currentScenario) return;

    this.scenarioService
      .getAgentsByScenario(currentScenario.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (agents) => {
          const colorMap = new Map<string, string>();
          const agentNameMap = new Map<string, Agent>();
          agents.forEach((agent) => {
            if (agent.display_text_color) {
              colorMap.set(agent.name, agent.display_text_color);
            }
            agentNameMap.set(agent.name, agent);
          });
          this.agentColorMap.set(colorMap);
          this.agentMap.set(agentNameMap);
        },
        error: (err: unknown) => {
          console.error('Failed to load agent colors:', err);
        },
      });
  }

  getStudentAvatarUrl(studentName: string | undefined): string {
    if (!studentName) return '';
    const agent = this.agentMap().get(studentName);
    if (!agent?.avatar_gcs_uri) return '';
    if (agent.avatar_gcs_uri.startsWith('gs://')) {
      return gcsUriToHttpUrl(agent.avatar_gcs_uri);
    }
    return `/${agent.avatar_gcs_uri}`;
  }

  getAgentColorClass(studentName: string | undefined): string {
    if (!studentName) return 'agent-teal';
    const color = this.agentColorMap().get(studentName);
    if (!color) return 'agent-teal';
    return AGENT_COLOR_CLASSES[color.toLowerCase()] || 'agent-teal';
  }

  private async getOrCreateAudioUrl(
    messageIndex: number,
    base64Audio: string,
  ): Promise<string | null> {
    const existing = this.loadedAudioUrls.get(messageIndex);
    if (existing) return existing;
    if (!base64Audio || base64Audio.trim().length === 0) return null;

    try {
      const binaryString = atob(base64Audio);
      const bytes = new Uint8Array(binaryString.length);
      for (let i = 0; i < binaryString.length; i++) {
        bytes[i] = binaryString.charCodeAt(i);
      }
      const blob = new Blob([bytes], { type: 'audio/mp3' });
      const audioUrl = URL.createObjectURL(blob);
      this.loadedAudioUrls.set(messageIndex, audioUrl);
      return audioUrl;
    } catch (error) {
      console.error('Failed to create audio URL:', error);
      return null;
    }
  }

  private cleanupAllAudio(): void {
    this.pcmPlayer.stop();
    if (this.audioElement) {
      this.audioElement.pause();
      this.audioElement = null;
    }
    this.loadedAudioUrls.forEach((url) => URL.revokeObjectURL(url));
    this.loadedAudioUrls.clear();
    this.isPlaying.set(false);
    this.playingMessageIndex.set(null);
  }

  async togglePlayPauseForMessage(
    messageIndex: number,
    audioBase64: string | undefined,
    audioMimeType?: string,
    sampleRate?: number,
  ): Promise<void> {
    if (audioMimeType === 'audio/pcm') {
      this.togglePcmReplay(messageIndex, audioBase64, sampleRate ?? DEFAULT_PCM_SAMPLE_RATE);
      return;
    }

    if (this.playingMessageIndex() === messageIndex && this.audioElement) {
      this.toggleCurrentAudioElement();
      return;
    }

    this.pcmPlayer.stop();
    this.audioElement?.pause();

    const audioUrl = await this.getOrCreateAudioUrl(messageIndex, audioBase64 || '');
    if (!audioUrl) {
      console.error('Could not load audio for message', messageIndex);
      return;
    }

    await this.playAudioUrl(messageIndex, audioUrl);
  }

  private togglePcmReplay(
    messageIndex: number,
    audioBase64: string | undefined,
    sampleRate: number,
  ): void {
    if (this.playingMessageIndex() === messageIndex && this.pcmPlayer.isPlaying()) {
      this.pcmPlayer.stop();
      this.isPlaying.set(false);
      this.playingMessageIndex.set(null);
      return;
    }
    if (!audioBase64) return;
    this.audioElement?.pause();
    this.pcmPlayer.stop();
    this.pcmPlayer.unlock(sampleRate);
    this.pcmPlayer.enqueueBase64Pcm(audioBase64, sampleRate);
    this.isPlaying.set(true);
    this.playingMessageIndex.set(messageIndex);
  }

  private toggleCurrentAudioElement(): void {
    if (!this.audioElement) return;
    if (this.isPlaying()) {
      this.audioElement.pause();
      this.isPlaying.set(false);
    } else {
      void this.audioElement.play();
      this.isPlaying.set(true);
    }
  }

  private async playAudioUrl(messageIndex: number, audioUrl: string): Promise<void> {
    this.audioElement = new Audio(audioUrl);
    this.audioElement.onended = () => {
      this.isPlaying.set(false);
      this.playingMessageIndex.set(null);
    };

    try {
      await this.audioElement.play();
      this.isPlaying.set(true);
      this.playingMessageIndex.set(messageIndex);
    } catch (error) {
      console.error('Failed to play audio:', error);
      this.isPlaying.set(false);
      this.playingMessageIndex.set(null);
    }
  }

  isMessagePlaying(messageIndex: number): boolean {
    return this.playingMessageIndex() === messageIndex && this.isPlaying();
  }

  getAudioState(message: { audio_base64?: string }): 'ready' | 'none' {
    return message.audio_base64 && message.audio_base64.length > 0 ? 'ready' : 'none';
  }

  hasAudioForMessage(message: { audio_base64?: string }): boolean {
    return this.getAudioState(message) === 'ready';
  }

  getAudioIcon(messageIndex: number): string {
    return this.isMessagePlaying(messageIndex) ? 'pause_circle' : 'play_circle';
  }

  getAudioTooltip(messageIndex: number): string {
    return this.isMessagePlaying(messageIndex) ? 'Pause' : 'Play';
  }

  async toggleRecording(): Promise<void> {
    if (this.isRecording()) {
      this.stopRecording();
    } else {
      await this.startRecording();
    }
  }

  private async startRecording(): Promise<void> {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
        ? 'audio/webm;codecs=opus'
        : 'audio/webm';

      this.mediaRecorder = new MediaRecorder(stream, { mimeType });
      this.recordedChunks = [];

      this.mediaRecorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          this.recordedChunks.push(event.data);
        }
      };

      this.mediaRecorder.onstop = async () => {
        stream.getTracks().forEach((track) => track.stop());
        if (this.recordedChunks.length > 0) {
          const audioBlob = new Blob(this.recordedChunks, { type: mimeType });
          this.cleanupRecordedAudio();
          this.recordedAudioUrl.set(URL.createObjectURL(audioBlob));
          await this.sendAudioMessage(audioBlob);
        }
      };

      this.mediaRecorder.start();
      this.isRecording.set(true);
    } catch (error) {
      console.error('Failed to start recording:', error);
      this.error.set('Could not access microphone. Please check permissions.');
    }
  }

  private stopRecording(): void {
    if (this.mediaRecorder && this.mediaRecorder.state !== 'inactive') {
      this.mediaRecorder.stop();
    }
    this.isRecording.set(false);
  }

  private cleanupRecordedAudio(): void {
    if (this.recordedAudioElement) {
      this.recordedAudioElement.pause();
      this.recordedAudioElement = null;
    }
    const currentUrl = this.recordedAudioUrl();
    if (currentUrl) {
      URL.revokeObjectURL(currentUrl);
    }
    this.recordedAudioUrl.set(null);
    this.isPlayingRecordedAudio.set(false);
  }

  togglePlayRecordedAudio(): void {
    const audioUrl = this.recordedAudioUrl();
    if (!audioUrl) return;

    if (this.recordedAudioElement && this.isPlayingRecordedAudio()) {
      this.recordedAudioElement.pause();
      this.isPlayingRecordedAudio.set(false);
      return;
    }

    if (!this.recordedAudioElement) {
      this.recordedAudioElement = new Audio(audioUrl);
      this.recordedAudioElement.onended = () => {
        this.isPlayingRecordedAudio.set(false);
      };
    }

    void this.recordedAudioElement.play();
    this.isPlayingRecordedAudio.set(true);
  }

  clearRecordedAudio(): void {
    this.cleanupRecordedAudio();
  }

  private async sendAudioMessage(audioBlob: Blob): Promise<void> {
    const arrayBuffer = await audioBlob.arrayBuffer();
    if (this.destroyRef.destroyed) return;
    const uint8Array = new Uint8Array(arrayBuffer);
    let binary = '';
    for (let i = 0; i < uint8Array.length; i++) {
      binary += String.fromCharCode(uint8Array[i]);
    }
    const audioBase64 = btoa(binary);

    this.isLoading.set(true);
    this.error.set('');

    const scenarioId = this.scenarioService.loadedCurrentScenario()?.id;
    const wbPayload = this.whiteboardEnabled()
      ? this.whiteboardService.buildTurnPayload(
          () => this.whiteboardRef()?.captureSnapshot() ?? null,
        )
      : undefined;
    this.sseClient.unlockAudioPlayback();
    const turn$ = wbPayload
      ? this.chatGraphService.sendAudioTurn(
          audioBase64,
          audioBlob.type || 'audio/webm',
          null,
          scenarioId,
          wbPayload,
        )
      : this.chatGraphService.sendAudioTurn(
          audioBase64,
          audioBlob.type || 'audio/webm',
          null,
          scenarioId,
        );
    turn$
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.isLoading.set(false)),
      )
      .subscribe({
        error: (error: Error) => {
          this.error.set(error.message);
        },
      });
  }

  onSubmit(): void {
    const text = this.userInput().trim();
    if (!text) return;

    this.sseClient.unlockAudioPlayback();
    this.isLoading.set(true);
    this.error.set('');
    this.userInput.set('');

    const scenarioId = this.scenarioService.loadedCurrentScenario()?.id;
    const wbPayload = this.whiteboardEnabled()
      ? this.whiteboardService.buildTurnPayload(
          () => this.whiteboardRef()?.captureSnapshot() ?? null,
        )
      : undefined;
    const turn$ = wbPayload
      ? this.chatGraphService.sendTurn(text, null, scenarioId, wbPayload)
      : this.chatGraphService.sendTurn(text, null, scenarioId);
    turn$
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.isLoading.set(false)),
      )
      .subscribe({
        error: (error: Error) => {
          this.error.set(error.message);
        },
      });
  }

  protected onExportZip(): void {
    const runId = this.activeRunId();
    if (!runId) return;
    this.whiteboardService
      .downloadResearchExport(runId, 'zip')
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (blob) => {
          const url = URL.createObjectURL(blob);
          const link = document.createElement('a');
          link.href = url;
          link.download = `rehearsed-${runId}.zip`;
          link.click();
          URL.revokeObjectURL(url);
        },
        error: (err: Error) => {
          this.error.set(err.message || 'Failed to export session ZIP.');
        },
      });
  }

  protected onBoardStrokeAdded = (stroke: Parameters<WhiteboardService['addFreehandStroke']>[0]) =>
    this.whiteboardService.addFreehandStroke(stroke);

  protected onBoardStampGroup = (evt: { itemCount: number; label: string }) =>
    this.whiteboardService.stampEqualGroup(evt.itemCount, evt.label);

  protected onBoardStampLine = (evt: { slope: number; yIntercept: number; label: string }) =>
    this.whiteboardService.stampLinearEquation(evt.slope, evt.yIntercept, evt.label);

  protected onBoardElementPinned = (elementId: string | null) =>
    this.whiteboardService.pinElement(elementId);

  protected onBoardElementLabeled = (evt: { elementId: string; label: string }) =>
    this.whiteboardService.labelElement(evt.elementId, evt.label);

  protected onBoardElementErased = (elementId: string) =>
    this.whiteboardService.eraseElement(elementId);

  protected onBoardStrokeErased = (strokeId: string) =>
    this.whiteboardService.eraseStroke(strokeId);

  protected onBoardCleared = () => this.whiteboardService.clearBoard();

  protected onBoardUndo = () => this.whiteboardService.undo();

  protected onBoardRedo = () => this.whiteboardService.redo();

  onEndScenario(): void {
    this.isLoading.set(true);
    this.error.set('');

    this.chatGraphService
      .endSessionAndFetchSummary()
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.isLoading.set(false)),
      )
      .subscribe({
        next: (summaryFeedback) => {
          const hasFeedback =
            typeof summaryFeedback === 'string'
              ? summaryFeedback.trim().length > 0
              : summaryFeedback !== null;
          if (hasFeedback) {
            this.openFeedbackDialog();
          }
        },
        error: (error: Error) => {
          this.error.set(error.message);
        },
      });
  }

  private openFeedbackDialog(): void {
    this.dialog.open(ScenarioFeedbackDialog, {
      width: '90vw',
      maxWidth: '1200px',
      height: '90vh',
      maxHeight: '800px',
      disableClose: false,
      panelClass: 'scenario-feedback-dialog-panel',
    });
  }
}
