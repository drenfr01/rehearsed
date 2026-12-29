import { Component, inject, signal } from '@angular/core';
import { form, FormField, minLength, required } from '@angular/forms/signals';
import { MatDialogModule, MatDialogRef, MAT_DIALOG_DATA } from '@angular/material/dialog';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatIconModule } from '@angular/material/icon';
import { AgentPersonalityResponse, AgentPersonalityUpdate } from '@core/api';

export interface EditPersonalityDialogData {
  personality: AgentPersonalityResponse;
}

export type EditPersonalityDialogResult = AgentPersonalityUpdate;

interface EditPersonalityFormModel {
  name: string;
  personality_description: string;
}

@Component({
  selector: 'app-edit-personality-dialog',
  imports: [
    FormField,
    MatDialogModule,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatIconModule,
  ],
  templateUrl: './edit-personality-dialog.html',
})
export class EditPersonalityDialog {
  private readonly dialogRef = inject(
    MatDialogRef<EditPersonalityDialog, EditPersonalityDialogResult>,
  );
  protected readonly data: EditPersonalityDialogData = inject(MAT_DIALOG_DATA);

  private readonly model = signal<EditPersonalityFormModel>({
    name: this.data.personality.name,
    personality_description: this.data.personality.personality_description,
  });

  protected readonly editForm = form(this.model, (s) => {
    required(s.name, { message: 'Name is required' });
    minLength(s.name, 2, { message: 'Name must be at least 2 characters' });
    required(s.personality_description, { message: 'Description is required' });
    minLength(s.personality_description, 10, {
      message: 'Description must be at least 10 characters',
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
