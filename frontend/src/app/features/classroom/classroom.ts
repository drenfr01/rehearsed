import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  afterNextRender,
  computed,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatDialog } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatIconModule } from '@angular/material/icon';
import { MatInputModule } from '@angular/material/input';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AgentResponse } from '@core/api';
import { Message } from '@core/models/chat-graph.model';
import { ChatGraphService } from '@core/services/chat-graph.service';
import { ClassroomAudioService } from '@core/services/classroom-audio.service';
import { ScenarioService } from '@core/services/scenario.service';
import { getAgentColorClass } from '@core/utils/agent-display-colors.util';
import { resolveAvatarUrl } from '@core/utils/gcs-uri.util';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue } from '@core/utils/resource.util';
import {
  SessionFeedbackDialog,
  SessionFeedbackDialogData,
} from '@shared/dialogs/session-feedback-dialog/session-feedback-dialog';
import { finalize } from 'rxjs';
import { ClassroomStatus } from './classroom-status/classroom-status';

interface ClassroomMessageViewModel {
  message: Message;
  trackKey: string;
  speakerLabel: string;
  avatarUrl: string;
  colorClass: string;
  audioKey: string | null;
  hasAudio: boolean;
  isPlaying: boolean;
  audioIcon: string;
  audioTooltip: string;
}

@Component({
  selector: 'app-classroom',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatButtonModule,
    MatIconModule,
    MatSlideToggleModule,
    MatTooltipModule,
    FormsModule,
    ClassroomStatus,
  ],
  templateUrl: './classroom.html',
  styleUrl: './classroom.css',
})
export class Classroom {
  private readonly destroyRef = inject(DestroyRef);
  private readonly chatGraphService = inject(ChatGraphService);
  private readonly scenarioService = inject(ScenarioService);
  private readonly audioService = inject(ClassroomAudioService);
  private readonly dialog = inject(MatDialog);

  protected readonly isLoading = signal(false);
  protected readonly userInput = signal('');
  protected readonly error = signal('');

  protected readonly messages = this.chatGraphService.loadedGraphMessages;
  protected readonly inlineFeedback = this.chatGraphService.loadedInlineFeedback;
  protected readonly feedbackStatus = this.chatGraphService.loadedFeedbackStatus;
  protected readonly transcribedText = this.chatGraphService.loadedTranscribedText;
  protected readonly warnings = this.chatGraphService.loadedWarnings;
  protected readonly isStreaming = this.chatGraphService.loadedIsStreaming;
  protected readonly isRecording = this.audioService.isRecording;
  protected readonly recordedAudioUrl = this.audioService.recordedAudioUrl;
  protected readonly isPlayingRecordedAudio = this.audioService.isPlayingRecorded;

  private readonly agentsResource = this.scenarioService.createAgentsByScenarioResource(
    () => this.scenarioService.loadedCurrentScenario()?.id ?? null,
  );
  protected readonly agents = computed<AgentResponse[]>(() =>
    safeResourceValue(this.agentsResource, []),
  );
  protected readonly isAgentsLoading = computed(() => this.agentsResource.isLoading());
  protected readonly agentsError = computed(() => {
    const err = this.agentsResource.error();
    return err ? `Failed to load students: ${extractHttpErrorMessage(err, 'Unknown error')}` : '';
  });

  protected readonly messageViewModels = computed<ClassroomMessageViewModel[]>(() => {
    const agentsByName = new Map(this.agents().map((agent) => [agent.name, agent]));
    const playingKey = this.audioService.playingKey();

    return this.messages().map((message, index) => {
      const agent = message.student_name ? agentsByName.get(message.student_name) : undefined;
      const audioKey = message.turn_id ?? message.audio_id ?? null;
      const hasAudio =
        message.role === 'assistant' &&
        (!!message.has_audio ||
          !!message.audio_base64 ||
          this.audioService.hasAudio(audioKey ?? undefined));
      const isPlaying = !!audioKey && playingKey === audioKey;
      const speakerLabel =
        message.student_name || (message.role === 'assistant' ? 'Student...' : 'Teacher');

      return {
        message,
        trackKey: message.turn_id
          ? `${message.role}-${message.turn_id}`
          : `${message.role}-${index}`,
        speakerLabel,
        avatarUrl: resolveAvatarUrl(agent?.avatar_gcs_uri),
        colorClass: getAgentColorClass(agent?.display_text_color, 'student'),
        audioKey,
        hasAudio,
        isPlaying,
        audioIcon: isPlaying ? 'pause_circle' : 'play_circle',
        audioTooltip: isPlaying ? 'Pause audio' : 'Play audio',
      };
    });
  });

  constructor() {
    afterNextRender(() => {
      const pendingPrompt = this.chatGraphService.consumePendingInitialPrompt();
      if (pendingPrompt) {
        this.submitTurn(pendingPrompt);
      }
    });
  }

  togglePlayPauseForMessage(vm: ClassroomMessageViewModel): void {
    if (!vm.audioKey) return;
    this.audioService.togglePlay(vm.audioKey, vm.message.audio_base64);
  }

  async toggleRecording(): Promise<void> {
    if (this.isRecording()) {
      this.audioService.stopRecording();
      return;
    }
    this.error.set('');
    const started = await this.audioService.startRecording((blob) => {
      void this.sendAudioMessage(blob);
    });
    if (!started) {
      this.error.set('Could not access microphone. Please check permissions.');
    }
  }

  togglePlayRecordedAudio(): void {
    this.audioService.togglePlayRecorded();
  }

  clearRecordedAudio(): void {
    this.audioService.clearRecordedAudio();
  }

  onSubmit(): void {
    const text = this.userInput().trim();
    if (!text) return;
    this.userInput.set('');
    this.submitTurn(text);
  }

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
            this.openFeedbackDialog(summaryFeedback);
          }
        },
        error: (err: unknown) => {
          this.error.set(extractHttpErrorMessage(err, 'Failed to generate summary feedback.'));
        },
      });
  }

  private submitTurn(text: string): void {
    this.isLoading.set(true);
    this.error.set('');

    const scenarioId = this.scenarioService.loadedCurrentScenario()?.id;
    this.chatGraphService
      .sendTurn(text, null, scenarioId)
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.isLoading.set(false)),
      )
      .subscribe({
        error: (err: unknown) => {
          this.error.set(extractHttpErrorMessage(err, 'Failed to send classroom turn.'));
        },
      });
  }

  private async sendAudioMessage(audioBlob: Blob): Promise<void> {
    const arrayBuffer = await audioBlob.arrayBuffer();
    if (this.destroyRef.destroyed) return;
    const uint8Array = new Uint8Array(arrayBuffer);
    let binary = '';
    const chunkSize = 0x8000;
    for (let i = 0; i < uint8Array.length; i += chunkSize) {
      binary += String.fromCharCode(...uint8Array.subarray(i, i + chunkSize));
    }
    const audioBase64 = btoa(binary);

    this.isLoading.set(true);
    this.error.set('');
    const scenarioId = this.scenarioService.loadedCurrentScenario()?.id;
    this.chatGraphService
      .sendLegacyAudioMessage(audioBase64, scenarioId)
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.isLoading.set(false)),
      )
      .subscribe({
        error: (err: unknown) => {
          this.error.set(extractHttpErrorMessage(err, 'Failed to transcribe voice message.'));
        },
      });
  }

  private openFeedbackDialog(feedback: SessionFeedbackDialogData['feedback']): void {
    const data: SessionFeedbackDialogData = {
      feedback,
      newSessionRoute: '/app/scenario-selection',
      onBeforeNavigate: () => this.chatGraphService.resetGraphMessages(),
    };
    this.dialog.open<SessionFeedbackDialog, SessionFeedbackDialogData>(SessionFeedbackDialog, {
      data,
      width: '90vw',
      maxWidth: '1200px',
      height: '90vh',
      maxHeight: '800px',
      disableClose: false,
      panelClass: 'scenario-feedback-dialog-panel',
    });
  }
}
