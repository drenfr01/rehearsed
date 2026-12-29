import { Component, computed, DestroyRef, effect, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterModule } from '@angular/router';
import { FormBuilder, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatTableModule } from '@angular/material/table';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatDialogModule, MatDialog } from '@angular/material/dialog';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatChipsModule } from '@angular/material/chips';
import { FeedbackCreate, FeedbackResponse, FeedbackType } from '@core/api';
import { ScenarioService } from '@core/services/scenario.service';
import { UserContentService } from '@core/services/user-content.service';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue, updateResourceValue } from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';
import {
  EditFeedbackDialog,
  EditFeedbackDialogData,
  EditFeedbackDialogResult,
} from '@shared/dialogs/edit-feedback-dialog/edit-feedback-dialog';

@Component({
  selector: 'app-user-feedback',
  imports: [
    RouterModule,
    ReactiveFormsModule,
    MatTableModule,
    MatButtonModule,
    MatIconModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatDialogModule,
    MatSnackBarModule,
    MatTooltipModule,
    MatChipsModule,
    LoadingSpinner,
  ],
  templateUrl: './user-feedback.html',
  styleUrl: './user-feedback.css',
})
export class UserFeedback {
  private readonly userContentService = inject(UserContentService);
  private readonly scenarioService = inject(ScenarioService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder);
  private readonly snackBar = inject(MatSnackBar);
  private readonly dialog = inject(MatDialog);

  private readonly feedbacksResource = this.userContentService.createMyFeedbackResource();
  private readonly scenariosResource = this.scenarioService.createScenariosResource();
  private loadErrorShown = false;

  readonly feedbacks = computed(() => safeResourceValue(this.feedbacksResource, []));
  readonly scenarios = computed(() => safeResourceValue(this.scenariosResource, []));
  readonly isLoading = computed(
    () => this.feedbacksResource.isLoading() || this.scenariosResource.isLoading(),
  );
  readonly showCreateForm = signal(false);
  readonly feedbackTypes: FeedbackType[] = ['inline', 'summary'];
  readonly displayedColumns: string[] = [
    'id',
    'feedback_type',
    'scenario',
    'objective',
    'created_at',
    'actions',
  ];

  createFeedbackForm: FormGroup;

  constructor() {
    this.createFeedbackForm = this.fb.group({
      feedback_type: ['inline', [Validators.required]],
      scenario_id: [null, [Validators.required]],
      objective: ['', [Validators.required, Validators.minLength(1)]],
      instructions: ['', [Validators.required, Validators.minLength(1)]],
      constraints: ['', [Validators.required, Validators.minLength(1)]],
      context: ['', [Validators.required, Validators.minLength(1)]],
      output_format: [''],
    });

    effect(() => {
      const error = this.feedbacksResource.error() ?? this.scenariosResource.error();
      if (error && !this.loadErrorShown) {
        this.loadErrorShown = true;
        console.error('Failed to load data', error);
        this.snackBar.open('Failed to load data', 'Close', { duration: 3000 });
      } else if (!error) {
        this.loadErrorShown = false;
      }
    });
  }

  toggleCreateForm() {
    this.showCreateForm.set(!this.showCreateForm());
    if (!this.showCreateForm()) {
      this.createFeedbackForm.reset({ feedback_type: 'inline', scenario_id: null });
    }
  }

  createFeedback() {
    if (!this.createFeedbackForm.valid) return;
    const feedbackData: FeedbackCreate = this.createFeedbackForm.value;
    this.userContentService
      .createFeedback(feedbackData)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (feedback) => {
          updateResourceValue(this.feedbacksResource, [], (feedbacks) => [...feedbacks, feedback]);
          this.snackBar.open('Feedback created successfully', 'Close', { duration: 3000 });
          this.createFeedbackForm.reset({ feedback_type: 'inline', scenario_id: null });
          this.showCreateForm.set(false);
        },
        error: (error: unknown) => {
          console.error('Failed to create feedback', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to create feedback'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  openEditDialog(feedback: FeedbackResponse) {
    const dialogData: EditFeedbackDialogData = {
      feedback,
      scenarios: this.scenarios(),
    };
    const dialogRef = this.dialog.open(EditFeedbackDialog, {
      width: '800px',
      maxHeight: '90vh',
      data: dialogData,
    });

    dialogRef
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((result: EditFeedbackDialogResult | undefined) => {
        if (result) {
          this.saveEdit(feedback.id, result);
        }
      });
  }

  private saveEdit(feedbackId: number, data: EditFeedbackDialogResult) {
    this.userContentService
      .updateFeedback(feedbackId, data)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updatedFeedback) => {
          updateResourceValue(this.feedbacksResource, [], (feedbacks) =>
            feedbacks.map((f) => (f.id === feedbackId ? updatedFeedback : f)),
          );
          this.snackBar.open('Feedback updated successfully', 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to update feedback', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to update feedback'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  deleteFeedback(feedbackId: number, feedbackType: FeedbackType) {
    if (!confirm(`Are you sure you want to delete the "${feedbackType}" feedback?`)) return;
    this.userContentService
      .deleteFeedback(feedbackId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          updateResourceValue(this.feedbacksResource, [], (feedbacks) =>
            feedbacks.filter((f) => f.id !== feedbackId),
          );
          this.snackBar.open('Feedback deleted successfully', 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to delete feedback', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to delete feedback'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  getFeedbackTypeLabel(type: FeedbackType): string {
    return type === 'inline' ? 'Inline' : 'Summary';
  }

  truncateText(text: string, maxLength: number = 100): string {
    if (!text) return '-';
    return text.length > maxLength ? text.substring(0, maxLength) + '...' : text;
  }

  getScenarioName(scenarioId: number): string {
    const scenario = this.scenarios().find((s) => s.id === scenarioId);
    return scenario?.name || 'Unknown';
  }

  formatDate(dateString: string | null | undefined): string {
    if (!dateString) return 'N/A';
    return new Date(dateString).toLocaleString();
  }
}
