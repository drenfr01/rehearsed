import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { ScenarioWithOwnerResponse } from '@core/api';
import { ScenarioService } from '@core/services/scenario.service';
import { UserContentService } from '@core/services/user-content.service';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue } from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';

@Component({
  selector: 'app-scenario-selection',
  imports: [
    ReactiveFormsModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatButtonModule,
    MatIconModule,
    MatTooltipModule,
    MatSnackBarModule,
    LoadingSpinner,
  ],
  templateUrl: './scenario-selection.html',
  styleUrl: './scenario-selection.css',
})
export class ScenarioSelection {
  private readonly scenarioService = inject(ScenarioService);
  private readonly userContentService = inject(UserContentService);
  private readonly snackBar = inject(MatSnackBar);
  private readonly destroyRef = inject(DestroyRef);
  private readonly router = inject(Router);

  private readonly scenariosResource = this.scenarioService.createScenariosResource();
  private readonly isSubmitting = signal(false);
  private readonly submitError = signal('');

  protected readonly copyingScenarioId = signal<number | null>(null);
  protected readonly allScenarios = computed(() => safeResourceValue(this.scenariosResource, []));
  protected readonly isLoading = computed(
    () => this.scenariosResource.isLoading() || this.isSubmitting(),
  );
  protected readonly error = computed(() => {
    const submitErr = this.submitError();
    if (submitErr) return submitErr;
    const loadErr = this.scenariosResource.error();
    return loadErr ? extractHttpErrorMessage(loadErr, 'Failed to load scenarios') : '';
  });

  protected readonly globalScenarios = computed(() =>
    this.allScenarios().filter((s) => s.is_global === true || s.owner_id === null),
  );
  protected readonly myScenarios = computed(() =>
    this.allScenarios().filter((s) => s.is_global === false && s.owner_id !== null),
  );

  form = new FormGroup({
    selectedScenario: new FormControl<ScenarioWithOwnerResponse | null>(null, [
      Validators.required,
    ]),
  });

  loadScenarios() {
    this.submitError.set('');
    this.scenariosResource.reload();
  }

  get selectedScenario(): ScenarioWithOwnerResponse | null {
    return this.form.get('selectedScenario')?.value || null;
  }

  copyToMyScenarios(scenario: ScenarioWithOwnerResponse) {
    this.copyingScenarioId.set(scenario.id);
    this.userContentService
      .copyGlobalScenario(scenario.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          this.snackBar.open(`Copied "${scenario.name}" to My Scenarios`, 'Close', {
            duration: 3000,
          });
          this.loadScenarios();
          this.copyingScenarioId.set(null);
        },
        error: (error: unknown) => {
          console.error('Failed to copy scenario', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to copy scenario'), 'Close', {
            duration: 5000,
          });
          this.copyingScenarioId.set(null);
        },
      });
  }

  selectScenario(scenario: ScenarioWithOwnerResponse) {
    this.form.patchValue({ selectedScenario: scenario });
    this.onSubmit();
  }

  onSubmit() {
    if (this.form.invalid) return;

    const selectedScenario = this.form.value.selectedScenario;
    if (!selectedScenario) return;

    this.isSubmitting.set(true);
    this.submitError.set('');
    this.scenarioService
      .setCurrentScenario(selectedScenario.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        error: (error: unknown) => {
          this.submitError.set(extractHttpErrorMessage(error, 'Failed to select scenario'));
          this.isSubmitting.set(false);
        },
        complete: () => {
          this.isSubmitting.set(false);
          this.router.navigate(['/app/scenario-overview'], { replaceUrl: true });
        },
      });
  }
}
