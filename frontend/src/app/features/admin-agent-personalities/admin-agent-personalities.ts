import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterModule } from '@angular/router';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { MatTableModule } from '@angular/material/table';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatDialogModule, MatDialog } from '@angular/material/dialog';
import { MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
  AgentPersonalityCreate,
  AgentPersonalityResponse,
  AgentPersonalityUpdate,
} from '@core/api';
import { AdminService } from '@core/services/admin.service';
import { buildCreatePersonalityForm } from '@core/utils/content-forms.util';
import { createCrudList } from '@core/utils/crud-list.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';
import { DisplayDatePipe } from '@shared/pipes/display-date.pipe';
import { MarkdownPipe } from '@shared/pipes/markdown.pipe';
import {
  EditPersonalityDialog,
  EditPersonalityDialogData,
  EditPersonalityDialogResult,
} from '@shared/dialogs/edit-personality-dialog/edit-personality-dialog';

@Component({
  selector: 'app-admin-agent-personalities',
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
    DisplayDatePipe,
    MarkdownPipe,
  ],
  templateUrl: './admin-agent-personalities.html',
  styleUrl: './admin-agent-personalities.css',
})
export class AdminAgentPersonalities {
  private readonly adminService = inject(AdminService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder).nonNullable;
  private readonly dialog = inject(MatDialog);

  private readonly personalitiesList = createCrudList<
    AgentPersonalityResponse,
    number,
    AgentPersonalityCreate,
    AgentPersonalityUpdate
  >({
    resource: this.adminService.createAgentPersonalitiesResource(),
    getId: (p) => p.id,
    entityLabel: 'Agent personality',
    loadErrorMessage: 'Failed to load agent personalities',
    create: (data) => this.adminService.createAgentPersonality(data),
    update: (id, data) => this.adminService.updateAgentPersonality(id, data),
    remove: (id) => this.adminService.deleteAgentPersonality(id),
  });

  readonly personalities = this.personalitiesList.items;
  readonly isLoading = this.personalitiesList.isLoading;
  readonly showCreateForm = signal(false);
  readonly displayedColumns: string[] = [
    'id',
    'name',
    'personality_description',
    'created_at',
    'actions',
  ];

  readonly createPersonalityForm = buildCreatePersonalityForm(this.fb);

  toggleCreateForm(): void {
    this.showCreateForm.set(!this.showCreateForm());
    if (!this.showCreateForm()) {
      this.createPersonalityForm.reset();
    }
  }

  createPersonality(): void {
    if (!this.createPersonalityForm.valid) return;
    this.personalitiesList.create(this.createPersonalityForm.getRawValue(), () => {
      this.createPersonalityForm.reset();
      this.showCreateForm.set(false);
    });
  }

  openEditDialog(personality: AgentPersonalityResponse): void {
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
          this.personalitiesList.update(personality.id, result);
        }
      });
  }

  deletePersonality(personalityId: number, name: string): void {
    this.personalitiesList.remove(
      personalityId,
      `Are you sure you want to delete agent personality "${name}"?`,
    );
  }
}
