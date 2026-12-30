import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  OnDestroy,
  OnInit,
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
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router } from '@angular/router';
import { AgentResponse, ScenarioWithOwnerResponse, SummaryFeedbackResponse } from '@core/api';
import { GeminiLiveService } from '@core/services/gemini-live.service';
import { ScenarioService } from '@core/services/scenario.service';
import { WhiteboardService } from '@core/services/whiteboard.service';
import { downloadBlob } from '@core/utils/blob-download.util';
import { resolveAvatarUrl } from '@core/utils/gcs-uri.util';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue } from '@core/utils/resource.util';
import {
  SessionFeedbackDialog,
  SessionFeedbackDialogData,
} from '@shared/dialogs/session-feedback-dialog/session-feedback-dialog';
import { SessionWhiteboardComponent } from '@shared/session-whiteboard/session-whiteboard.component';

@Component({
  selector: 'app-one-on-one-conversation',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    MatCardModule,
    MatButtonModule,
    MatIconModule,
    MatFormFieldModule,
    MatInputModule,
    MatTooltipModule,
    MatProgressSpinnerModule,
    FormsModule,
    SessionWhiteboardComponent,
  ],
  templateUrl: './one-on-one-conversation.html',
  styleUrl: './one-on-one-conversation.css',
})
export class OneOnOneConversation implements OnInit, OnDestroy {
  private readonly transcriptContainer = viewChild<ElementRef<HTMLElement>>('transcriptContainer');
  private readonly whiteboardRef = viewChild(SessionWhiteboardComponent);

  private readonly destroyRef = inject(DestroyRef);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly dialog = inject(MatDialog);
  private readonly geminiLive = inject(GeminiLiveService);
  private readonly scenarioService = inject(ScenarioService);
  private readonly whiteboardService = inject(WhiteboardService);

  protected readonly connectionState = this.geminiLive.connectionState;
  protected readonly transcript = this.geminiLive.transcript;
  protected readonly isRecording = this.geminiLive.isRecording;
  protected readonly runId = this.geminiLive.runId;
  private readonly localError = signal('');
  protected readonly error = computed(() => this.localError() || this.geminiLive.error());

  private readonly scenarioId = signal<number | null>(null);
  private readonly agentId = signal<string | null>(null);
  private readonly agentsResource = this.scenarioService.createAgentsByScenarioResource(
    this.scenarioId,
  );
  protected readonly agent = computed<AgentResponse | null>(() => {
    const targetId = this.agentId();
    if (!targetId) return null;
    return safeResourceValue(this.agentsResource, []).find((a) => a.id === targetId) ?? null;
  });
  protected readonly studentList = computed(() => {
    const current = this.agent();
    return current ? [current] : [];
  });
  protected readonly agentAvatarUrl = computed(() =>
    resolveAvatarUrl(this.agent()?.avatar_gcs_uri),
  );
  protected readonly scenario = signal<ScenarioWithOwnerResponse | null>(null);
  protected readonly textInput = signal('');
  protected readonly isConnecting = signal(false);
  protected readonly isGeneratingFeedback = signal(false);
  protected readonly whiteboardEnabled = computed(() =>
    Boolean(this.scenario()?.whiteboard_enabled),
  );

  private scrollTimeoutId: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    effect(() => {
      this.transcript();
      this.scrollToBottom();
    });
  }

  ngOnInit(): void {
    const params = this.route.snapshot.queryParams;
    const scenarioId = params['scenarioId'] ? Number(params['scenarioId']) : null;
    const agentId = params['agentId'] || null;

    if (!scenarioId || !agentId) {
      this.router.navigate(['/app/one-on-one-setup']);
      return;
    }

    this.scenarioId.set(scenarioId);
    this.agentId.set(agentId);
    this.scenario.set(this.scenarioService.loadedCurrentScenario());
    this.connectToGemini();
  }

  ngOnDestroy(): void {
    if (this.scrollTimeoutId !== null) {
      clearTimeout(this.scrollTimeoutId);
      this.scrollTimeoutId = null;
    }
    this.geminiLive.disconnect();
  }

  private async connectToGemini(): Promise<void> {
    const scenarioId = this.scenarioId();
    const agentId = this.agentId();
    if (!scenarioId || !agentId) return;
    this.isConnecting.set(true);
    try {
      await this.geminiLive.connect(scenarioId, agentId);
    } catch {
      // errors are surfaced via geminiLive.error signal
    } finally {
      this.isConnecting.set(false);
    }
  }

  async toggleMic(): Promise<void> {
    if (this.isRecording()) {
      this.geminiLive.stopRecording();
      return;
    }
    try {
      await this.geminiLive.startRecording();
    } catch {
      // errors are surfaced via geminiLive.error signal
    }
  }

  sendText(): void {
    const text = this.textInput().trim();
    if (!text) return;
    this.geminiLive.sendText(text);
    this.textInput.set('');
  }

  onTextKeydown(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      this.sendText();
    }
  }

  async endConversation(): Promise<void> {
    this.geminiLive.disconnect();

    if (!this.geminiLive.runId() || this.transcript().length === 0) {
      this.router.navigate(['/app/one-on-one-setup']);
      return;
    }

    this.isGeneratingFeedback.set(true);
    try {
      const feedback = await this.geminiLive.generateSummaryFeedback();
      this.isGeneratingFeedback.set(false);
      this.openFeedbackDialog(feedback);
    } catch {
      this.isGeneratingFeedback.set(false);
      this.router.navigate(['/app/one-on-one-setup']);
    }
  }

  protected onExportZip(): void {
    const activeRunId = this.runId();
    if (!activeRunId) return;
    this.localError.set('');
    this.whiteboardService
      .downloadResearchExport(activeRunId, 'zip')
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (blob) => downloadBlob(blob, `rehearsed-${activeRunId}.zip`),
        error: (err: unknown) => {
          this.localError.set(extractHttpErrorMessage(err, 'Failed to export session ZIP.'));
        },
      });
  }

  protected onBoardMutated(): void {
    this.geminiLive.scheduleWhiteboardSync(
      () => this.whiteboardRef()?.captureSnapshot('image/jpeg') ?? null,
    );
  }

  protected onWhiteboardLoadError(message: string): void {
    this.localError.set(message);
  }

  private openFeedbackDialog(feedback: SummaryFeedbackResponse | string): void {
    const data: SessionFeedbackDialogData = {
      feedback,
      newSessionRoute: '/app/one-on-one-setup',
    };
    const dialogRef = this.dialog.open(SessionFeedbackDialog, {
      data,
      width: '90vw',
      maxWidth: '1200px',
      height: '90vh',
      maxHeight: '800px',
      disableClose: false,
      panelClass: 'scenario-feedback-dialog-panel',
    });

    dialogRef.afterClosed().subscribe(() => {
      this.router.navigate(['/app/one-on-one-setup']);
    });
  }

  private scrollToBottom(): void {
    if (this.scrollTimeoutId !== null) {
      clearTimeout(this.scrollTimeoutId);
    }
    this.scrollTimeoutId = setTimeout(() => {
      this.scrollTimeoutId = null;
      const el = this.transcriptContainer()?.nativeElement;
      if (el) el.scrollTop = el.scrollHeight;
    }, 50);
  }
}
