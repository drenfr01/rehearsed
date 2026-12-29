import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router, RouterModule } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatChipsModule } from '@angular/material/chips';
import { MatIconModule } from '@angular/material/icon';
import { AgentResponse } from '@core/api';
import { Message } from '@core/models/chat-graph.model';
import { ChatGraphService } from '@core/services/chat-graph.service';
import { ScenarioService } from '@core/services/scenario.service';
import { gcsUriToHttpUrl } from '@core/utils/gcs-uri.util';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue } from '@core/utils/resource.util';

@Component({
  selector: 'app-scenario-overview',
  imports: [MatCardModule, MatButtonModule, MatChipsModule, MatIconModule, RouterModule],
  templateUrl: './scenario-overview.html',
  styleUrl: './scenario-overview.css',
})
export class ScenarioOverview {
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  private readonly chatGraphService = inject(ChatGraphService);
  private readonly scenarioService = inject(ScenarioService);

  private readonly submitError = signal('');
  protected readonly isLoading = signal(false);
  protected readonly scenario = this.scenarioService.loadedCurrentScenario;
  private readonly agentsResource = this.scenarioService.createAgentsByScenarioResource(
    () => this.scenario()?.id ?? null,
  );
  protected readonly agents = computed(() => safeResourceValue(this.agentsResource, []));
  protected readonly error = computed(() => {
    const submitErr = this.submitError();
    if (submitErr) return submitErr;
    const loadErr = this.agentsResource.error();
    return loadErr
      ? `Failed to load students: ${extractHttpErrorMessage(loadErr, 'Unknown error')}`
      : '';
  });

  getAvatarUrl(agent: AgentResponse): string {
    if (agent.avatar_gcs_uri) {
      if (agent.avatar_gcs_uri.startsWith('gs://')) {
        return gcsUriToHttpUrl(agent.avatar_gcs_uri);
      }
      return `/${agent.avatar_gcs_uri}`;
    }
    return '';
  }

  getDifficultyColor(difficulty: string): string {
    switch (difficulty) {
      case 'Beginner':
        return 'difficulty-beginner';
      case 'Intermediate':
        return 'difficulty-intermediate';
      case 'Advanced':
        return 'difficulty-advanced';
      default:
        return 'difficulty-default';
    }
  }

  onBeginSimulation() {
    const currentScenario = this.scenario();
    if (!currentScenario) return;

    this.isLoading.set(true);
    this.submitError.set('');

    const newMessage: Message = {
      role: 'user',
      content: currentScenario.initial_prompt,
    };

    this.chatGraphService
      .sendGraphRequest(
        {
          messages: [newMessage],
          is_resumption: false,
          resumption_text: '',
          resumption_approved: false,
        },
        true,
      )
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        error: (error: unknown) => {
          this.submitError.set(extractHttpErrorMessage(error, 'Failed to start simulation'));
          this.isLoading.set(false);
        },
        complete: () => {
          this.isLoading.set(false);
          this.router.navigate(['/app/classroom']);
        },
      });
  }
}
