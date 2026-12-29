import { Component, inject, signal } from '@angular/core';
import { form, FormField, minLength, required } from '@angular/forms/signals';
import { MatDialogModule, MatDialogRef, MAT_DIALOG_DATA } from '@angular/material/dialog';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatIconModule } from '@angular/material/icon';
import { ScenarioAdminResponse, ScenarioUpdateRequest, ScenarioWithOwnerResponse } from '@core/api';

export interface EditScenarioDialogData {
  scenario: ScenarioAdminResponse | ScenarioWithOwnerResponse;
}

export type EditScenarioDialogResult = ScenarioUpdateRequest;

interface EditScenarioFormModel {
  name: string;
  description: string;
  overview: string;
  system_instructions: string;
  initial_prompt: string;
  teaching_objectives: string;
}

@Component({
  selector: 'app-edit-scenario-dialog',
  imports: [
    FormField,
    MatDialogModule,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatIconModule,
  ],
  templateUrl: './edit-scenario-dialog.html',
})
export class EditScenarioDialog {
  private readonly dialogRef = inject(MatDialogRef<EditScenarioDialog, EditScenarioDialogResult>);
  protected readonly data: EditScenarioDialogData = inject(MAT_DIALOG_DATA);

  private readonly model = signal<EditScenarioFormModel>({
    name: this.data.scenario.name,
    description: this.data.scenario.description,
    overview: this.data.scenario.overview,
    system_instructions: this.data.scenario.system_instructions,
    initial_prompt: this.data.scenario.initial_prompt,
    teaching_objectives: this.data.scenario.teaching_objectives || '',
  });

  protected readonly editForm = form(this.model, (s) => {
    required(s.name, { message: 'Name is required' });
    minLength(s.name, 2, { message: 'Name must be at least 2 characters' });
    required(s.description, { message: 'Description is required' });
    minLength(s.description, 10, { message: 'Description must be at least 10 characters' });
    required(s.overview, { message: 'Overview is required' });
    minLength(s.overview, 10, { message: 'Overview must be at least 10 characters' });
    required(s.system_instructions, { message: 'System instructions are required' });
    minLength(s.system_instructions, 10, {
      message: 'System instructions must be at least 10 characters',
    });
    required(s.initial_prompt, { message: 'Initial prompt is required' });
    minLength(s.initial_prompt, 5, { message: 'Initial prompt must be at least 5 characters' });
    required(s.teaching_objectives, { message: 'Teaching objectives are required' });
    minLength(s.teaching_objectives, 5, {
      message: 'Teaching objectives must be at least 5 characters',
    });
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
