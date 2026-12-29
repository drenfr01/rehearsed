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
import { ScenarioAdminResponse, ScenarioCreateRequest } from '@core/api';
import { UserContentService } from '@core/services/user-content.service';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue, updateResourceValue } from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';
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
  ],
  templateUrl: './user-scenarios.html',
  styleUrl: './user-scenarios.css',
})
export class UserScenarios {
  private readonly userContentService = inject(UserContentService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder);
  private readonly snackBar = inject(MatSnackBar);
  private readonly dialog = inject(MatDialog);

  private readonly scenariosResource = this.userContentService.createMyScenariosResource();

  readonly scenarios = computed(() => safeResourceValue(this.scenariosResource, []));
  readonly isLoading = this.scenariosResource.isLoading;
  readonly showCreateForm = signal(false);
  readonly displayedColumns: string[] = ['id', 'name', 'description', 'created_at', 'actions'];

  createScenarioForm: FormGroup;

  constructor() {
    this.createScenarioForm = this.fb.group({
      name: ['', [Validators.required, Validators.minLength(2)]],
      description: ['', [Validators.required, Validators.minLength(10)]],
      overview: ['', [Validators.required, Validators.minLength(10)]],
      system_instructions: ['', [Validators.required, Validators.minLength(10)]],
      initial_prompt: ['', [Validators.required, Validators.minLength(5)]],
      teaching_objectives: ['', [Validators.required, Validators.minLength(5)]],
    });

    effect(() => {
      const error = this.scenariosResource.error();
      if (error) {
        console.error('Failed to load scenarios', error);
        this.snackBar.open('Failed to load scenarios', 'Close', { duration: 3000 });
      }
    });
  }

  toggleCreateForm() {
    this.showCreateForm.set(!this.showCreateForm());
    if (!this.showCreateForm()) {
      this.createScenarioForm.reset();
    }
  }

  createScenario() {
    if (!this.createScenarioForm.valid) return;
    const scenarioData: ScenarioCreateRequest = this.createScenarioForm.value;
    this.userContentService
      .createScenario(scenarioData)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (scenario) => {
          updateResourceValue(this.scenariosResource, [], (scenarios) => [...scenarios, scenario]);
          this.snackBar.open('Scenario created successfully', 'Close', { duration: 3000 });
          this.createScenarioForm.reset();
          this.showCreateForm.set(false);
        },
        error: (error: unknown) => {
          console.error('Failed to create scenario', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to create scenario'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  openEditDialog(scenario: ScenarioAdminResponse) {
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
          this.saveEdit(scenario.id, result);
        }
      });
  }

  private saveEdit(scenarioId: number, data: EditScenarioDialogResult) {
    this.userContentService
      .updateScenario(scenarioId, data)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updatedScenario) => {
          updateResourceValue(this.scenariosResource, [], (scenarios) =>
            scenarios.map((s) => (s.id === scenarioId ? updatedScenario : s)),
          );
          this.snackBar.open('Scenario updated successfully', 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to update scenario', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to update scenario'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  deleteScenario(scenarioId: number, name: string) {
    if (!confirm(`Are you sure you want to delete scenario "${name}"?`)) return;
    this.userContentService
      .deleteScenario(scenarioId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          updateResourceValue(this.scenariosResource, [], (scenarios) =>
            scenarios.filter((s) => s.id !== scenarioId),
          );
          this.snackBar.open('Scenario deleted successfully', 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to delete scenario', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to delete scenario'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  formatDate(dateString: string | null | undefined): string {
    if (!dateString) return 'N/A';
    return new Date(dateString).toLocaleString();
  }
}
