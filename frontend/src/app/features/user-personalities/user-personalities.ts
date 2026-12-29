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
import { MatDialogModule, MatDialog } from '@angular/material/dialog';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AgentPersonalityCreate, AgentPersonalityResponse } from '@core/api';
import { UserContentService } from '@core/services/user-content.service';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue, updateResourceValue } from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';
import {
  EditPersonalityDialog,
  EditPersonalityDialogData,
  EditPersonalityDialogResult,
} from '@shared/dialogs/edit-personality-dialog/edit-personality-dialog';

@Component({
  selector: 'app-user-personalities',
  imports: [
    RouterModule,
    ReactiveFormsModule,
    MatTableModule,
    MatButtonModule,
    MatIconModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatDialogModule,
    MatSnackBarModule,
    MatTooltipModule,
    LoadingSpinner,
  ],
  templateUrl: './user-personalities.html',
  styleUrl: './user-personalities.css',
})
export class UserPersonalities {
  private readonly userContentService = inject(UserContentService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder);
  private readonly snackBar = inject(MatSnackBar);
  private readonly dialog = inject(MatDialog);

  private readonly personalitiesResource =
    this.userContentService.createMyAgentPersonalitiesResource();

  readonly personalities = computed(() => safeResourceValue(this.personalitiesResource, []));
  readonly isLoading = this.personalitiesResource.isLoading;
  readonly showCreateForm = signal(false);
  readonly displayedColumns: string[] = [
    'id',
    'name',
    'personality_description',
    'created_at',
    'actions',
  ];

  createPersonalityForm: FormGroup;

  constructor() {
    this.createPersonalityForm = this.fb.group({
      name: ['', [Validators.required, Validators.minLength(2)]],
      personality_description: ['', [Validators.required, Validators.minLength(10)]],
    });

    effect(() => {
      const error = this.personalitiesResource.error();
      if (error) {
        console.error('Failed to load agent personalities', error);
        this.snackBar.open('Failed to load agent personalities', 'Close', { duration: 3000 });
      }
    });
  }

  toggleCreateForm() {
    this.showCreateForm.set(!this.showCreateForm());
    if (!this.showCreateForm()) {
      this.createPersonalityForm.reset();
    }
  }

  createPersonality() {
    if (!this.createPersonalityForm.valid) return;
    const personalityData: AgentPersonalityCreate = this.createPersonalityForm.value;
    this.userContentService
      .createAgentPersonality(personalityData)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (personality) => {
          updateResourceValue(this.personalitiesResource, [], (personalities) => [
            ...personalities,
            personality,
          ]);
          this.snackBar.open('Agent personality created successfully', 'Close', {
            duration: 3000,
          });
          this.createPersonalityForm.reset();
          this.showCreateForm.set(false);
        },
        error: (error: unknown) => {
          console.error('Failed to create agent personality', error);
          this.snackBar.open(
            extractHttpErrorMessage(error, 'Failed to create agent personality'),
            'Close',
            { duration: 5000 },
          );
        },
      });
  }

  openEditDialog(personality: AgentPersonalityResponse) {
    const dialogData: EditPersonalityDialogData = { personality };
    const dialogRef = this.dialog.open(EditPersonalityDialog, {
      width: '600px',
      data: dialogData,
    });

    dialogRef
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((result: EditPersonalityDialogResult | undefined) => {
        if (result) {
          this.saveEdit(personality.id, result);
        }
      });
  }

  private saveEdit(personalityId: number, data: EditPersonalityDialogResult) {
    this.userContentService
      .updateAgentPersonality(personalityId, data)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updatedPersonality) => {
          updateResourceValue(this.personalitiesResource, [], (personalities) =>
            personalities.map((p) => (p.id === personalityId ? updatedPersonality : p)),
          );
          this.snackBar.open('Agent personality updated successfully', 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to update agent personality', error);
          this.snackBar.open(
            extractHttpErrorMessage(error, 'Failed to update agent personality'),
            'Close',
            { duration: 5000 },
          );
        },
      });
  }

  deletePersonality(personalityId: number, name: string) {
    if (!confirm(`Are you sure you want to delete agent personality "${name}"?`)) return;
    this.userContentService
      .deleteAgentPersonality(personalityId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          updateResourceValue(this.personalitiesResource, [], (personalities) =>
            personalities.filter((p) => p.id !== personalityId),
          );
          this.snackBar.open('Agent personality deleted successfully', 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to delete agent personality', error);
          this.snackBar.open(
            extractHttpErrorMessage(error, 'Failed to delete agent personality'),
            'Close',
            { duration: 5000 },
          );
        },
      });
  }

  formatDate(dateString: string | null | undefined): string {
    if (!dateString) return 'N/A';
    return new Date(dateString).toLocaleString();
  }
}
