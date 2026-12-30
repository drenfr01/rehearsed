import {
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
import { ActivatedRoute, Router } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { AgentResponse, ScenarioWithOwnerResponse, SummaryFeedbackResponse } from '@core/api';
import { FreehandStroke } from '@core/models/whiteboard.model';
import { GeminiLiveService } from '@core/services/gemini-live.service';
import { ScenarioService } from '@core/services/scenario.service';
import { WhiteboardService } from '@core/services/whiteboard.service';
import { resolveAvatarUrl } from '@core/utils/gcs-uri.util';
import { safeResourceValue } from '@core/utils/resource.util';
import {
  SessionFeedbackDialog,
  SessionFeedbackDialogData,
} from '@shared/dialogs/session-feedback-dialog/session-feedback-dialog';
import { WhiteboardComponent } from '@shared/whiteboard/whiteboard.component';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { FormsModule } from '@angular/forms';

@Component({
  selector: 'app-one-on-one-conversation',
  imports: [
    MatCardModule,
    MatButtonModule,
    MatIconModule,
    MatFormFieldModule,
    MatInputModule,
    MatTooltipModule,
    MatProgressSpinnerModule,
    FormsModule,
    WhiteboardComponent,
  ],
  templateUrl: './one-on-one-conversation.html',
  styleUrl: './one-on-one-conversation.css',
})
export class OneOnOneConversation implements OnInit, OnDestroy {
  private readonly transcriptContainer = viewChild<ElementRef<HTMLElement>>('transcriptContainer');
  private readonly whiteboardRef = viewChild(WhiteboardComponent);

  private readonly destroyRef = inject(DestroyRef);

  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private dialog = inject(MatDialog);
  private geminiLive = inject(GeminiLiveService);
  private scenarioService = inject(ScenarioService);
  private readonly whiteboardService = inject(WhiteboardService);

  protected connectionState = this.geminiLive.connectionState;
  protected transcript = this.geminiLive.transcript;
  protected isRecording = this.geminiLive.isRecording;
  protected error = this.geminiLive.error;
  protected readonly runId = this.geminiLive.runId;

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
  protected readonly agentAvatarUrl = computed(() =>
    resolveAvatarUrl(this.agent()?.avatar_gcs_uri),
  );
  protected scenario = signal<ScenarioWithOwnerResponse | null>(null);
  protected textInput = signal('');
  protected isConnecting = signal(false);
  protected isGeneratingFeedback = signal(false);

  protected readonly whiteboardEnabled = computed(() =>
    Boolean(this.scenario()?.whiteboard_enabled),
  );
  protected readonly boardElements = this.whiteboardService.elements;
  protected readonly boardStrokes = this.whiteboardService.freehandStrokes;
  protected readonly boardFocusedId = this.whiteboardService.focusedElementId;
  protected readonly boardNarrator = this.whiteboardService.narratedBoard;
  protected readonly boardVersion = this.whiteboardService.boardVersion;
  protected readonly boardCanUndo = this.whiteboardService.canUndo;
  protected readonly boardCanRedo = this.whiteboardService.canRedo;
  protected readonly boardConflictNotice = this.whiteboardService.conflictNotice;
  protected readonly studentColorMap = computed<ReadonlyMap<string, string>>(() => {
    const map = new Map<string, string>();
    const current = this.agent();
    if (current?.display_text_color) {
      map.set(current.id, current.display_text_color);
      map.set(current.name, current.display_text_color);
    }
    return map;
  });

  private lastLoadedBoardRunId: string | null = null;
  private scrollTimeoutId: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    effect(() => {
      this.transcript();
      this.scrollToBottom();
    });
    effect(() => {
      const activeRunId = this.runId();
      if (this.whiteboardEnabled() && activeRunId && activeRunId !== this.lastLoadedBoardRunId) {
        this.lastLoadedBoardRunId = activeRunId;
        this.whiteboardService
          .loadState(activeRunId)
          .pipe(takeUntilDestroyed(this.destroyRef))
          .subscribe({ error: () => undefined });
      }
    });
  }

  ngOnInit() {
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

  ngOnDestroy() {
    if (this.scrollTimeoutId !== null) {
      clearTimeout(this.scrollTimeoutId);
      this.scrollTimeoutId = null;
    }
    this.geminiLive.disconnect();
  }

  private async connectToGemini() {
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

  async toggleMic() {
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

  sendText() {
    const text = this.textInput().trim();
    if (!text) return;
    this.geminiLive.sendText(text);
    this.textInput.set('');
  }

  onTextKeydown(event: KeyboardEvent) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      this.sendText();
    }
  }

  async endConversation() {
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

  private openFeedbackDialog(feedback: SummaryFeedbackResponse | string) {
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

  private scrollToBottom() {
    if (this.scrollTimeoutId !== null) {
      clearTimeout(this.scrollTimeoutId);
    }
    this.scrollTimeoutId = setTimeout(() => {
      this.scrollTimeoutId = null;
      const el = this.transcriptContainer()?.nativeElement;
      if (el) el.scrollTop = el.scrollHeight;
    }, 50);
  }

  protected onExportZip(): void {
    const activeRunId = this.runId();
    if (!activeRunId) return;
    this.whiteboardService
      .downloadResearchExport(activeRunId, 'zip')
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (blob) => {
          const url = URL.createObjectURL(blob);
          const link = document.createElement('a');
          link.href = url;
          link.download = `rehearsed-${activeRunId}.zip`;
          link.click();
          URL.revokeObjectURL(url);
        },
      });
  }

  private scheduleBoardSync(): void {
    this.geminiLive.scheduleWhiteboardSync(() => this.whiteboardRef()?.captureSnapshot() ?? null);
  }

  protected onBoardStrokeAdded = (stroke: FreehandStroke): void => {
    this.whiteboardService.addFreehandStroke(stroke);
    this.scheduleBoardSync();
  };

  protected onBoardStampGroup = (evt: { itemCount: number; label: string }): void => {
    this.whiteboardService.stampEqualGroup(evt.itemCount, evt.label);
    this.scheduleBoardSync();
  };

  protected onBoardStampLine = (evt: {
    slope: number;
    yIntercept: number;
    label: string;
  }): void => {
    this.whiteboardService.stampLinearEquation(evt.slope, evt.yIntercept, evt.label);
    this.scheduleBoardSync();
  };

  protected onBoardElementPinned = (elementId: string | null): void => {
    this.whiteboardService.pinElement(elementId);
    this.scheduleBoardSync();
  };

  protected onBoardElementLabeled = (evt: { elementId: string; label: string }): void => {
    this.whiteboardService.labelElement(evt.elementId, evt.label);
    this.scheduleBoardSync();
  };

  protected onBoardElementErased = (elementId: string): void => {
    this.whiteboardService.eraseElement(elementId);
    this.scheduleBoardSync();
  };

  protected onBoardStrokeErased = (strokeId: string): void => {
    this.whiteboardService.eraseStroke(strokeId);
    this.scheduleBoardSync();
  };

  protected onBoardCleared = (): void => {
    this.whiteboardService.clearBoard();
    this.scheduleBoardSync();
  };

  protected onBoardUndo = (): void => {
    this.whiteboardService.undo();
    this.scheduleBoardSync();
  };

  protected onBoardRedo = (): void => {
    this.whiteboardService.redo();
    this.scheduleBoardSync();
  };
}
