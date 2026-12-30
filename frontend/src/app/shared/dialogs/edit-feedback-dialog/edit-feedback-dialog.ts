import { Component, inject, signal } from '@angular/core';
import { form, FormField, required } from '@angular/forms/signals';
import { MatDialogModule, MatDialogRef, MAT_DIALOG_DATA } from '@angular/material/dialog';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatIconModule } from '@angular/material/icon';
import { MatSelectModule } from '@angular/material/select';
import {
  FeedbackResponse,
  FeedbackType,
  FeedbackUpdate,
  ScenarioAdminResponse,
  ScenarioWithOwnerResponse,
} from '@core/api';

export interface EditFeedbackDialogData {
  feedback: FeedbackResponse;
  scenarios: readonly (ScenarioAdminResponse | ScenarioWithOwnerResponse)[];
}

export type EditFeedbackDialogResult = FeedbackUpdate;

interface EditFeedbackFormModel {
  feedback_type: FeedbackType;
  scenario_id: number;
  objective: string;
  instructions: string;
  constraints: string;
  context: string;
  output_format: string;
}

@Component({
  selector: 'app-edit-feedback-dialog',
  imports: [
    FormField,
    MatDialogModule,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatIconModule,
    MatSelectModule,
  ],
  templateUrl: './edit-feedback-dialog.html',
})
export class EditFeedbackDialog {
  private readonly dialogRef = inject(MatDialogRef<EditFeedbackDialog, EditFeedbackDialogResult>);
  protected readonly data: EditFeedbackDialogData = inject(MAT_DIALOG_DATA);

  protected readonly feedbackTypeOptions: ReadonlyArray<{ value: FeedbackType; label: string }> = [
    { value: 'inline', label: 'Inline Feedback' },
    { value: 'summary', label: 'Summary Feedback' },
  ];

  private readonly model = signal<EditFeedbackFormModel>({
    feedback_type: this.data.feedback.feedback_type,
    scenario_id: this.data.feedback.scenario_id,
    objective: this.data.feedback.objective || '',
    instructions: this.data.feedback.instructions || '',
    constraints: this.data.feedback.constraints || '',
    context: this.data.feedback.context || '',
    output_format: this.data.feedback.output_format || '',
  });

  protected readonly editForm = form(this.model, (s) => {
    required(s.feedback_type, { message: 'Feedback type is required' });
    required(s.scenario_id, { message: 'Scenario is required' });
    required(s.objective, { message: 'Objective is required' });
    required(s.instructions, { message: 'Instructions are required' });
    required(s.constraints, { message: 'Constraints are required' });
    required(s.context, { message: 'Context is required' });
  });

  protected onCancel(): void {
    this.dialogRef.close();
  }

  protected onSave(): void {
    if (this.editForm().valid()) {
      this.dialogRef.close(this.model());
    }
  }
}
