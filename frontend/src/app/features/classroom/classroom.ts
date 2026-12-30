import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  afterRenderEffect,
  computed,
  effect,
  inject,
  signal,
  viewChild,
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
import { WhiteboardService } from '@core/services/whiteboard.service';
import { getAgentColorClass } from '@core/utils/agent-display-colors.util';
import { userAudioKey } from '@core/utils/chat-graph.util';
import { resolveAvatarUrl } from '@core/utils/gcs-uri.util';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue } from '@core/utils/resource.util';
import {
  SessionFeedbackDialog,
  SessionFeedbackDialogData,
} from '@shared/dialogs/session-feedback-dialog/session-feedback-dialog';
import { WhiteboardComponent } from '@shared/whiteboard/whiteboard.component';
import { finalize } from 'rxjs';
import { ClassroomStatus } from './classroom-status/classroom-status';

const TRANSCRIBING_LABEL = 'Transcribing...';

interface ClassroomMessageViewModel {
  message: Message;
  trackKey: string;
  speakerLabel: string;
  avatarUrl: string;
  colorClass: string;
  audioKey: string | null;
  hasAudio: boolean;
  isPlaying: boolean;
  isTranscribing: boolean;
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
    WhiteboardComponent,
  ],
  templateUrl: './classroom.html',
  styleUrl: './classroom.css',
})
export class Classroom {
  private readonly destroyRef = inject(DestroyRef);
  private readonly chatGraphService = inject(ChatGraphService);
  private readonly scenarioService = inject(ScenarioService);
  private readonly audioService = inject(ClassroomAudioService);
  private readonly whiteboardService = inject(WhiteboardService);
  private readonly dialog = inject(MatDialog);
  private readonly whiteboardRef = viewChild(WhiteboardComponent);
  private lastLoadedBoardRunId: string | null = null;

  private readonly messagesContainer = viewChild<ElementRef<HTMLElement>>('messagesContainer');
  private readonly feedbackContainer = viewChild<ElementRef<HTMLElement>>('feedbackContainer');

  protected readonly isLoading = signal(false);
  protected readonly userInput = signal('');
  protected readonly error = signal('');

  protected readonly messages = this.chatGraphService.loadedGraphMessages;
  protected readonly inlineFeedback = this.chatGraphService.loadedInlineFeedback;
  protected readonly feedbackStatus = this.chatGraphService.loadedFeedbackStatus;
  protected readonly warnings = this.chatGraphService.loadedWarnings;
  protected readonly isStreaming = this.chatGraphService.loadedIsStreaming;
  protected readonly activeRunId = this.chatGraphService.loadedActiveRunId;
  protected readonly isRecording = this.audioService.isRecording;
  protected readonly isFeedbackPending = computed(
    () => this.feedbackStatus() === 'pending' || this.isStreaming(),
  );
  protected readonly inputPlaceholder = computed(() =>
    this.isRecording()
      ? 'Listening... click stop when finished'
      : 'Type your response or question to the students...',
  );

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

  protected readonly whiteboardEnabled = computed(() =>
    Boolean(this.scenarioService.loadedCurrentScenario()?.whiteboard_enabled),
  );
  protected readonly inlineFeedbackEnabled = computed(
    () => this.scenarioService.loadedCurrentScenario()?.in_the_moment_feedback_enabled !== false,
  );
  protected readonly studentColorMap = computed<ReadonlyMap<string, string>>(() => {
    const map = new Map<string, string>();
    for (const agent of this.agents()) {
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

  protected readonly messageViewModels = computed<ClassroomMessageViewModel[]>(() => {
    const agentsByName = new Map(this.agents().map((agent) => [agent.name, agent]));
    const playingKey = this.audioService.playingKey();

    return this.messages().map((message, index) => {
      const isUser = message.role === 'user';
      const agent = message.student_name ? agentsByName.get(message.student_name) : undefined;
      const audioKey = this.resolveMessageAudioKey(message);
      const hasAudio = this.resolveMessageHasAudio(message, audioKey);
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
        isTranscribing: isUser && message.content === TRANSCRIBING_LABEL,
        audioIcon: isPlaying ? 'pause_circle' : 'play_circle',
        audioTooltip: this.resolveAudioTooltip(isUser, isPlaying),
      };
    });
  });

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

    afterNextRender(() => {
      const pendingPrompt = this.chatGraphService.consumePendingInitialPrompt();
      if (pendingPrompt) {
        this.submitTurn(pendingPrompt);
      }
    });

    afterRenderEffect(() => {
      const currentMessages = this.messages();
      const lastMessageLength =
        currentMessages.length > 0 ? currentMessages[currentMessages.length - 1].content.length : 0;
      const container = this.messagesContainer()?.nativeElement;
      if (container && (currentMessages.length > 0 || lastMessageLength > 0)) {
        container.scrollTop = container.scrollHeight;
      }
    });

    afterRenderEffect(() => {
      const feedbackCount = this.inlineFeedback().length;
      const pending = this.isFeedbackPending();
      const container = this.feedbackContainer()?.nativeElement;
      if (container && (feedbackCount > 0 || pending)) {
        container.scrollTop = container.scrollHeight;
      }
    });
  }

  togglePlayPauseForMessage(vm: ClassroomMessageViewModel): void {
    if (!vm.audioKey) return;
    this.audioService.togglePlay(vm.audioKey, vm.message.audio_base64);
  }

  async toggleRecording(): Promise<void> {
    if (this.isRecording()) {
      this.audioService.unlockPlayback();
      this.audioService.stopRecording();
      return;
    }
    this.audioService.unlockPlayback();
    this.error.set('');
    const started = await this.audioService.startRecording((blob) => {
      void this.sendAudioMessage(blob);
    });
    if (!started) {
      this.error.set('Could not access microphone. Please check permissions.');
    }
  }

  onSubmit(): void {
    const text = this.userInput().trim();
    if (!text) return;
    this.audioService.unlockPlayback();
    this.userInput.set('');
    this.submitTurn(text);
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
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        },
        error: (err: unknown) => {
          this.error.set(extractHttpErrorMessage(err, 'Failed to export session ZIP.'));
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
        error: (err: unknown) => {
          this.error.set(extractHttpErrorMessage(err, 'Failed to send classroom turn.'));
        },
      });
  }

  private sendAudioMessage(audioBlob: Blob): void {
    this.isLoading.set(true);
    this.error.set('');
    const scenarioId = this.scenarioService.loadedCurrentScenario()?.id;
    const wbPayload = this.whiteboardEnabled()
      ? this.whiteboardService.buildTurnPayload(
          () => this.whiteboardRef()?.captureSnapshot() ?? null,
        )
      : undefined;
    const turn$ = wbPayload
      ? this.chatGraphService.sendAudioTurn(audioBlob, null, scenarioId, wbPayload)
      : this.chatGraphService.sendAudioTurn(audioBlob, null, scenarioId);
    turn$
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

  private resolveMessageAudioKey(message: Message): string | null {
    if (!message.turn_id) return null;
    return message.role === 'user' ? userAudioKey(message.turn_id) : message.turn_id;
  }

  private resolveMessageHasAudio(message: Message, audioKey: string | null): boolean {
    if (message.role === 'user') {
      return this.audioService.hasAudio(audioKey ?? undefined);
    }
    return (
      !!message.has_audio ||
      !!message.audio_base64 ||
      this.audioService.hasAudio(audioKey ?? undefined)
    );
  }

  private resolveAudioTooltip(isUser: boolean, isPlaying: boolean): string {
    if (isUser) {
      return isPlaying ? 'Pause your recording' : 'Play your recording';
    }
    return isPlaying ? 'Pause audio' : 'Play audio';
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
