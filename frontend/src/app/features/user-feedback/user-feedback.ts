import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterModule } from '@angular/router';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { MatTableModule } from '@angular/material/table';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatDialogModule, MatDialog } from '@angular/material/dialog';
import { MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatChipsModule } from '@angular/material/chips';
import { FeedbackCreate, FeedbackResponse, FeedbackType, FeedbackUpdate } from '@core/api';
import { ScenarioService } from '@core/services/scenario.service';
import { UserContentService } from '@core/services/user-content.service';
import { buildCreateFeedbackForm, toFeedbackCreatePayload } from '@core/utils/content-forms.util';
import { createCrudList } from '@core/utils/crud-list.util';
import { buildNameLookup, FEEDBACK_TYPE_LABELS } from '@core/utils/format.util';
import { safeResourceValue } from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';
import { DisplayDatePipe } from '@shared/pipes/display-date.pipe';
import { TruncatePipe } from '@shared/pipes/truncate.pipe';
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
    DisplayDatePipe,
    TruncatePipe,
  ],
  templateUrl: './user-feedback.html',
  styleUrl: './user-feedback.css',
})
export class UserFeedback {
  private readonly userContentService = inject(UserContentService);
  private readonly scenarioService = inject(ScenarioService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder).nonNullable;
  private readonly dialog = inject(MatDialog);

  private readonly scenariosResource = this.scenarioService.createScenariosResource();
  private readonly feedbacksList = createCrudList<
    FeedbackResponse,
    number,
    FeedbackCreate,
    FeedbackUpdate
  >({
    resource: this.userContentService.createMyFeedbackResource(),
    getId: (f) => f.id,
    entityLabel: 'Feedback',
    loadErrorMessage: 'Failed to load data',
    extraErrorWatchers: [{ resource: this.scenariosResource, message: 'Failed to load data' }],
    create: (data) => this.userContentService.createFeedback(data),
    update: (id, data) => this.userContentService.updateFeedback(id, data),
    remove: (id) => this.userContentService.deleteFeedback(id),
  });

  readonly feedbacks = this.feedbacksList.items;
  readonly scenarios = computed(() => safeResourceValue(this.scenariosResource, []));
  readonly scenarioNames = computed(() => buildNameLookup(this.scenarios()));
  readonly isLoading = computed(
    () => this.feedbacksList.isLoading() || this.scenariosResource.isLoading(),
  );
  readonly showCreateForm = signal(false);
  readonly feedbackTypes: readonly FeedbackType[] = ['inline', 'summary'];
  readonly feedbackTypeLabels = FEEDBACK_TYPE_LABELS;
  readonly displayedColumns: string[] = [
    'id',
    'feedback_type',
    'scenario',
    'objective',
    'created_at',
    'actions',
  ];

  readonly createFeedbackForm = buildCreateFeedbackForm(this.fb);

  toggleCreateForm(): void {
    this.showCreateForm.set(!this.showCreateForm());
    if (!this.showCreateForm()) {
      this.createFeedbackForm.reset({ feedback_type: 'inline', scenario_id: null });
    }
  }

  createFeedback(): void {
    if (!this.createFeedbackForm.valid) return;
    const payload = toFeedbackCreatePayload(this.createFeedbackForm);
    if (!payload) return;
    this.feedbacksList.create(payload, () => {
      this.createFeedbackForm.reset({ feedback_type: 'inline', scenario_id: null });
      this.showCreateForm.set(false);
    });
  }

  openEditDialog(feedback: FeedbackResponse): void {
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
          this.feedbacksList.update(feedback.id, result);
        }
      });
  }

  deleteFeedback(feedbackId: number, feedbackType: FeedbackType): void {
    this.feedbacksList.remove(
      feedbackId,
      `Are you sure you want to delete the "${feedbackType}" feedback?`,
    );
  }
}
