import {
  Component,
  computed,
  inject,
  signal,
  OnInit,
  OnDestroy,
  ElementRef,
  effect,
  viewChild,
} from '@angular/core';
import { ActivatedRoute, Router } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { AgentResponse, ScenarioWithOwnerResponse } from '@core/api';
import { GeminiLiveService } from '@core/services/gemini-live.service';
import { ScenarioService } from '@core/services/scenario.service';
import { SummaryFeedbackResponse } from '@core/models/chat-graph.model';
import { gcsUriToHttpUrl } from '@core/utils/gcs-uri.util';
import { safeResourceValue } from '@core/utils/resource.util';
import {
  SessionFeedbackDialog,
  SessionFeedbackDialogData,
} from '../../shared/dialogs/session-feedback-dialog/session-feedback-dialog';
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
  ],
  templateUrl: './one-on-one-conversation.html',
  styleUrl: './one-on-one-conversation.css',
})
export class OneOnOneConversation implements OnInit, OnDestroy {
  private readonly transcriptContainer = viewChild<ElementRef<HTMLElement>>('transcriptContainer');

  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private dialog = inject(MatDialog);
  private geminiLive = inject(GeminiLiveService);
  private scenarioService = inject(ScenarioService);

  protected connectionState = this.geminiLive.connectionState;
  protected transcript = this.geminiLive.transcript;
  protected isRecording = this.geminiLive.isRecording;
  protected error = this.geminiLive.error;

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
  protected scenario = signal<ScenarioWithOwnerResponse | null>(null);
  protected textInput = signal('');
  protected isConnecting = signal(false);
  protected isGeneratingFeedback = signal(false);

  private scrollTimeoutId: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    effect(() => {
      this.transcript();
      this.scrollToBottom();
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

  getAgentAvatarUrl(): string {
    const a = this.agent();
    if (!a?.avatar_gcs_uri) return '';
    if (a.avatar_gcs_uri.startsWith('gs://')) return gcsUriToHttpUrl(a.avatar_gcs_uri);
    return `/${a.avatar_gcs_uri}`;
  }

  toggleMic() {
    if (this.isRecording()) {
      this.geminiLive.stopRecording();
    } else {
      this.geminiLive.startRecording();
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

    const scenarioId = this.scenarioId();
    if (!scenarioId || this.transcript().length === 0) {
      this.router.navigate(['/app/one-on-one-setup']);
      return;
    }

    this.isGeneratingFeedback.set(true);
    try {
      const feedback = await this.geminiLive.generateSummaryFeedback(scenarioId);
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
}
