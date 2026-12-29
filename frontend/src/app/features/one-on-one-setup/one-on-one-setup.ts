import { Component, computed, DestroyRef, inject, linkedSignal, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatSelectModule } from '@angular/material/select';
import { MatFormFieldModule } from '@angular/material/form-field';
import { AgentResponse, ScenarioWithOwnerResponse } from '@core/api';
import { ScenarioService } from '@core/services/scenario.service';
import { gcsUriToHttpUrl } from '@core/utils/gcs-uri.util';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue } from '@core/utils/resource.util';

@Component({
  selector: 'app-one-on-one-setup',
  imports: [
    MatCardModule,
    MatButtonModule,
    MatIconModule,
    MatSelectModule,
    MatFormFieldModule,
    FormsModule,
  ],
  templateUrl: './one-on-one-setup.html',
  styleUrl: './one-on-one-setup.css',
})
export class OneOnOneSetup {
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  private readonly scenarioService = inject(ScenarioService);

  private readonly scenariosResource = this.scenarioService.createScenariosResource();
  protected readonly selectedScenario = signal<ScenarioWithOwnerResponse | null>(null);
  private readonly agentsResource = this.scenarioService.createAgentsByScenarioResource(
    () => this.selectedScenario()?.id ?? null,
  );
  protected readonly selectedAgent = linkedSignal<
    ScenarioWithOwnerResponse | null,
    AgentResponse | null
  >({
    source: this.selectedScenario,
    computation: () => null,
  });

  private readonly isSubmitting = signal(false);
  private readonly submitError = signal('');

  protected readonly scenarios = computed(() => safeResourceValue(this.scenariosResource, []));
  protected readonly agents = computed(() => safeResourceValue(this.agentsResource, []));
  protected readonly isLoading = computed(
    () => this.scenariosResource.isLoading() || this.isSubmitting(),
  );
  protected readonly error = computed(() => {
    const submitErr = this.submitError();
    if (submitErr) return submitErr;
    const scenarioErr = this.scenariosResource.error();
    if (scenarioErr) return extractHttpErrorMessage(scenarioErr, 'Failed to load scenarios');
    const agentsErr = this.agentsResource.error();
    return agentsErr
      ? `Failed to load agents: ${extractHttpErrorMessage(agentsErr, 'Unknown error')}`
      : '';
  });

  protected readonly canBegin = computed(
    () => this.selectedScenario() !== null && this.selectedAgent() !== null,
  );

  onScenarioChange(scenario: ScenarioWithOwnerResponse) {
    this.submitError.set('');
    this.selectedScenario.set(scenario);
  }

  onAgentSelect(agent: AgentResponse) {
    this.selectedAgent.set(agent);
  }

  getAvatarUrl(agent: AgentResponse): string {
    if (agent.avatar_gcs_uri) {
      if (agent.avatar_gcs_uri.startsWith('gs://')) {
        return gcsUriToHttpUrl(agent.avatar_gcs_uri);
      }
      return `/${agent.avatar_gcs_uri}`;
    }
    return '';
  }

  onBegin() {
    const scenario = this.selectedScenario();
    const agent = this.selectedAgent();
    if (!scenario || !agent) return;

    this.isSubmitting.set(true);
    this.submitError.set('');
    this.scenarioService
      .setCurrentScenario(scenario.id)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        complete: () => {
          this.isSubmitting.set(false);
          this.router.navigate(['/app/one-on-one'], {
            queryParams: {
              scenarioId: scenario.id,
              agentId: agent.id,
            },
          });
        },
        error: (err: unknown) => {
          this.submitError.set(extractHttpErrorMessage(err, 'Failed to start conversation'));
          this.isSubmitting.set(false);
        },
      });
  }
}
