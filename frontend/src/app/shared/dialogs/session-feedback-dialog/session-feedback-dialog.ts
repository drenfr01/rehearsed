import { Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { Router } from '@angular/router';
import { SummaryFeedbackResponse } from '../../../core/models/chat-graph.model';
import { downloadFeedbackAsPdf } from '../../../core/utils/pdf-download.util';
import { FeedbackDisplay } from '../../feedback-display/feedback-display';

export interface SessionFeedbackDialogData {
  feedback: SummaryFeedbackResponse | string | null;
  newSessionRoute: string;
  onBeforeNavigate?: () => void;
}

@Component({
  selector: 'app-session-feedback-dialog',
  imports: [MatDialogModule, MatButtonModule, MatIconModule, FeedbackDisplay],
  templateUrl: './session-feedback-dialog.html',
  styleUrl: './session-feedback-dialog.css',
})
export class SessionFeedbackDialog {
  private readonly dialogRef = inject(MatDialogRef<SessionFeedbackDialog>);
  private readonly router = inject(Router);
  private readonly data: SessionFeedbackDialogData = inject(MAT_DIALOG_DATA);

  protected readonly feedbackData = this.data.feedback;

  async onDownloadSession(): Promise<void> {
    await downloadFeedbackAsPdf(this.feedbackData, 'session-feedback.pdf');
  }

  onNewSession(): void {
    this.data.onBeforeNavigate?.();
    this.dialogRef.close();
    this.router.navigate([this.data.newSessionRoute]);
  }

  onReturnHome(): void {
    this.data.onBeforeNavigate?.();
    this.dialogRef.close();
    this.router.navigate(['/app']);
  }
}
