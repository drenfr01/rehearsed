import {
  ChangeDetectionStrategy,
  Component,
  computed,
  DestroyRef,
  inject,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatChipsModule } from '@angular/material/chips';
import { MatIconModule } from '@angular/material/icon';
import { Router, RouterModule } from '@angular/router';
import { ChatGraphService } from '@core/services/chat-graph.service';
import { ClassroomAudioService } from '@core/services/classroom-audio.service';
import { ScenarioService } from '@core/services/scenario.service';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue } from '@core/utils/resource.util';
import { AvatarUrlPipe } from '@shared/pipes/avatar-url.pipe';
import { MarkdownPipe } from '@shared/pipes/markdown.pipe';
import { finalize } from 'rxjs';

@Component({
  selector: 'app-scenario-overview',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    MatCardModule,
    MatButtonModule,
    MatChipsModule,
    MatIconModule,
    RouterModule,
    AvatarUrlPipe,
    MarkdownPipe,
  ],
  templateUrl: './scenario-overview.html',
  styleUrl: './scenario-overview.css',
})
export class ScenarioOverview {
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  private readonly chatGraphService = inject(ChatGraphService);
  private readonly classroomAudio = inject(ClassroomAudioService);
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

  onBeginSimulation(): void {
    const currentScenario = this.scenario();
    if (!currentScenario) return;

    this.classroomAudio.unlockPlayback();
    this.isLoading.set(true);
    this.submitError.set('');

    this.chatGraphService
      .startClassroomRun(currentScenario.id, currentScenario.initial_prompt)
      .pipe(
        takeUntilDestroyed(this.destroyRef),
        finalize(() => this.isLoading.set(false)),
      )
      .subscribe({
        next: () => {
          void this.router.navigate(['/app/classroom']);
        },
        error: (error: unknown) => {
          this.submitError.set(extractHttpErrorMessage(error, 'Failed to start simulation'));
        },
      });
  }
}
