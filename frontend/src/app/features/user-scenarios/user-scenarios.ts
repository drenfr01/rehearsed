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
import { ScenarioAdminResponse, ScenarioCreateRequest, ScenarioUpdateRequest } from '@core/api';
import { UserContentService } from '@core/services/user-content.service';
import { buildCreateScenarioForm } from '@core/utils/content-forms.util';
import { createCrudList } from '@core/utils/crud-list.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';
import { DisplayDatePipe } from '@shared/pipes/display-date.pipe';
import {
  EditScenarioDialog,
  EditScenarioDialogData,
  EditScenarioDialogResult,
} from '@shared/dialogs/edit-scenario-dialog/edit-scenario-dialog';

@Component({
  selector: 'app-user-scenarios',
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
  ],
  templateUrl: './user-scenarios.html',
  styleUrl: './user-scenarios.css',
})
export class UserScenarios {
  private readonly userContentService = inject(UserContentService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder).nonNullable;
  private readonly dialog = inject(MatDialog);

  private readonly scenariosList = createCrudList<
    ScenarioAdminResponse,
    number,
    ScenarioCreateRequest,
    ScenarioUpdateRequest
  >({
    resource: this.userContentService.createMyScenariosResource(),
    getId: (s) => s.id,
    entityLabel: 'Scenario',
    create: (data) => this.userContentService.createScenario(data),
    update: (id, data) => this.userContentService.updateScenario(id, data),
    remove: (id) => this.userContentService.deleteScenario(id),
  });

  readonly scenarios = this.scenariosList.items;
  readonly isLoading = this.scenariosList.isLoading;
  readonly showCreateForm = signal(false);
  readonly displayedColumns: string[] = ['id', 'name', 'description', 'created_at', 'actions'];

  readonly createScenarioForm = buildCreateScenarioForm(this.fb);

  toggleCreateForm(): void {
    this.showCreateForm.set(!this.showCreateForm());
    if (!this.showCreateForm()) {
      this.createScenarioForm.reset();
    }
  }

  createScenario(): void {
    if (!this.createScenarioForm.valid) return;
    this.scenariosList.create(this.createScenarioForm.getRawValue(), () => {
      this.createScenarioForm.reset();
      this.showCreateForm.set(false);
    });
  }

  openEditDialog(scenario: ScenarioAdminResponse): void {
    const dialogData: EditScenarioDialogData = { scenario };
    const dialogRef = this.dialog.open(EditScenarioDialog, {
      width: '700px',
      maxHeight: '90vh',
      data: dialogData,
    });

    dialogRef
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((result: EditScenarioDialogResult | undefined) => {
        if (result) {
          this.scenariosList.update(scenario.id, result);
        }
      });
  }

  deleteScenario(scenarioId: number, name: string): void {
    this.scenariosList.remove(scenarioId, `Are you sure you want to delete scenario "${name}"?`);
  }
}
