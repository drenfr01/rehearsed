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
import { MatSelectModule } from '@angular/material/select';
import { MatDialogModule, MatDialog } from '@angular/material/dialog';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AgentCreate, AgentResponse } from '@core/api';
import { ScenarioService } from '@core/services/scenario.service';
import { UserContentService } from '@core/services/user-content.service';
import { AGENT_DISPLAY_COLORS } from '@core/utils/agent-display-colors.util';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue, updateResourceValue } from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';
import {
  EditAgentDialog,
  EditAgentDialogData,
  EditAgentDialogResult,
} from '@shared/dialogs/edit-agent-dialog/edit-agent-dialog';

@Component({
  selector: 'app-user-agents',
  imports: [
    RouterModule,
    ReactiveFormsModule,
    MatTableModule,
    MatButtonModule,
    MatIconModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatDialogModule,
    MatSnackBarModule,
    MatTooltipModule,
    LoadingSpinner,
  ],
  templateUrl: './user-agents.html',
  styleUrl: './user-agents.css',
})
export class UserAgents {
  private readonly userContentService = inject(UserContentService);
  private readonly scenarioService = inject(ScenarioService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder);
  private readonly snackBar = inject(MatSnackBar);
  private readonly dialog = inject(MatDialog);

  private readonly agentsResource = this.userContentService.createMyAgentsResource();
  private readonly scenariosResource = this.scenarioService.createScenariosResource();
  private readonly personalitiesResource =
    this.userContentService.createMyAgentPersonalitiesResource();
  private readonly voicesResource = this.userContentService.createAgentVoicesResource();
  private loadErrorShown = false;

  readonly agents = computed(() => safeResourceValue(this.agentsResource, []));
  readonly scenarios = computed(() => safeResourceValue(this.scenariosResource, []));
  readonly personalities = computed(() => safeResourceValue(this.personalitiesResource, []));
  readonly voices = computed(() => safeResourceValue(this.voicesResource, []));
  readonly isLoading = computed(
    () =>
      this.agentsResource.isLoading() ||
      this.scenariosResource.isLoading() ||
      this.personalitiesResource.isLoading() ||
      this.voicesResource.isLoading(),
  );
  readonly displayColors = AGENT_DISPLAY_COLORS;
  readonly showCreateForm = signal(false);
  readonly displayedColumns: string[] = [
    'id',
    'name',
    'scenario',
    'personality',
    'voice',
    'created_at',
    'actions',
  ];

  createAgentForm: FormGroup;

  constructor() {
    this.createAgentForm = this.fb.group({
      id: ['', [Validators.required, Validators.minLength(2)]],
      name: ['', [Validators.required, Validators.minLength(2)]],
      scenario_id: [null, [Validators.required]],
      agent_personality_id: [null, [Validators.required]],
      voice: [''],
      display_text_color: [''],
      objective: [''],
      instructions: [''],
      constraints: [''],
      context: [''],
    });

    effect(() => {
      const error =
        this.agentsResource.error() ??
        this.scenariosResource.error() ??
        this.personalitiesResource.error() ??
        this.voicesResource.error();
      if (error && !this.loadErrorShown) {
        this.loadErrorShown = true;
        console.error('Failed to load data', error);
        this.snackBar.open('Failed to load data', 'Close', { duration: 3000 });
      } else if (!error) {
        this.loadErrorShown = false;
      }
    });
  }

  toggleCreateForm() {
    this.showCreateForm.set(!this.showCreateForm());
    if (!this.showCreateForm()) {
      this.createAgentForm.reset();
    }
  }

  createAgent() {
    if (!this.createAgentForm.valid) return;
    const agentData: AgentCreate = this.createAgentForm.value;
    this.userContentService
      .createAgent(agentData)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (agent) => {
          updateResourceValue(this.agentsResource, [], (agents) => [...agents, agent]);
          this.snackBar.open('Agent created successfully', 'Close', { duration: 3000 });
          this.createAgentForm.reset();
          this.showCreateForm.set(false);
        },
        error: (error: unknown) => {
          console.error('Failed to create agent', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to create agent'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  openEditDialog(agent: AgentResponse) {
    const dialogData: EditAgentDialogData = {
      agent,
      scenarios: this.scenarios(),
      personalities: this.personalities(),
      voices: this.voices(),
    };
    const dialogRef = this.dialog.open(EditAgentDialog, {
      width: '700px',
      maxHeight: '90vh',
      data: dialogData,
    });

    dialogRef
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((result: EditAgentDialogResult | undefined) => {
        if (result) {
          this.saveEdit(agent.id, result);
        }
      });
  }

  private saveEdit(agentId: string, data: EditAgentDialogResult) {
    this.userContentService
      .updateAgent(agentId, data)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updatedAgent) => {
          updateResourceValue(this.agentsResource, [], (agents) =>
            agents.map((a) => (a.id === agentId ? updatedAgent : a)),
          );
          this.snackBar.open('Agent updated successfully', 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to update agent', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to update agent'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  deleteAgent(agentId: string, name: string) {
    if (!confirm(`Are you sure you want to delete agent "${name}"?`)) return;
    this.userContentService
      .deleteAgent(agentId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          updateResourceValue(this.agentsResource, [], (agents) =>
            agents.filter((a) => a.id !== agentId),
          );
          this.snackBar.open('Agent deleted successfully', 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to delete agent', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to delete agent'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  getScenarioName(scenarioId: number): string {
    const scenario = this.scenarios().find((s) => s.id === scenarioId);
    return scenario?.name || 'Unknown';
  }

  getPersonalityName(personalityId: number): string {
    const personality = this.personalities().find((p) => p.id === personalityId);
    return personality?.name || 'Unknown';
  }

  formatDate(dateString: string | null | undefined): string {
    if (!dateString) return 'N/A';
    return new Date(dateString).toLocaleString();
  }
}
