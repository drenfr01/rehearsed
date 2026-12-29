import { Component, inject, signal } from '@angular/core';
import { email, form, FormField, required } from '@angular/forms/signals';
import { MatDialogModule, MatDialogRef, MAT_DIALOG_DATA } from '@angular/material/dialog';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatIconModule } from '@angular/material/icon';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { UserResponse } from '@core/api';

export interface EditUserDialogData {
  user: UserResponse;
}

export interface EditUserDialogResult {
  email: string;
  is_admin: boolean;
}

@Component({
  selector: 'app-edit-user-dialog',
  imports: [
    FormField,
    MatDialogModule,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatIconModule,
    MatSlideToggleModule,
  ],
  templateUrl: './edit-user-dialog.html',
})
export class EditUserDialog {
  private readonly dialogRef = inject(MatDialogRef<EditUserDialog, EditUserDialogResult>);
  protected readonly data: EditUserDialogData = inject(MAT_DIALOG_DATA);

  private readonly model = signal<EditUserDialogResult>({
    email: this.data.user.email,
    is_admin: this.data.user.is_admin ?? false,
  });

  protected readonly editForm = form(this.model, (s) => {
    required(s.email, { message: 'Email is required' });
    email(s.email, { message: 'Please enter a valid email' });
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
