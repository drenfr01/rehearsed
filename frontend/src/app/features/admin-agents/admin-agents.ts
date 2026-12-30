import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterModule } from '@angular/router';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { MatTableModule } from '@angular/material/table';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatDialogModule, MatDialog } from '@angular/material/dialog';
import { MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AgentCreate, AgentResponse, AgentUpdate } from '@core/api';
import { AdminService } from '@core/services/admin.service';
import { UserContentService } from '@core/services/user-content.service';
import { buildCreateAgentForm, toAgentCreatePayload } from '@core/utils/content-forms.util';
import { createCrudList } from '@core/utils/crud-list.util';
import { buildNameLookup, buildVoiceLabelLookup } from '@core/utils/format.util';
import { safeResourceValue } from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';
import { DisplayDatePipe } from '@shared/pipes/display-date.pipe';
import {
  EditAgentDialog,
  EditAgentDialogData,
  EditAgentDialogResult,
} from '@shared/dialogs/edit-agent-dialog/edit-agent-dialog';

@Component({
  selector: 'app-admin-agents',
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
    DisplayDatePipe,
  ],
  templateUrl: './admin-agents.html',
  styleUrl: './admin-agents.css',
})
export class AdminAgents {
  private readonly adminService = inject(AdminService);
  private readonly userContentService = inject(UserContentService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder).nonNullable;
  private readonly dialog = inject(MatDialog);

  private readonly scenariosResource = this.adminService.createScenariosResource();
  private readonly personalitiesResource = this.adminService.createAgentPersonalitiesResource();
  private readonly voicesResource = this.userContentService.createAgentVoicesResource();
  private readonly avatarsResource = this.adminService.createAvatarsResource();

  private readonly agentsList = createCrudList<AgentResponse, string, AgentCreate, AgentUpdate>({
    resource: this.adminService.createAgentsResource(),
    getId: (a) => a.id,
    entityLabel: 'Agent',
    extraErrorWatchers: [
      { resource: this.scenariosResource, message: 'Failed to load scenarios' },
      { resource: this.personalitiesResource, message: 'Failed to load agent personalities' },
      { resource: this.voicesResource, message: 'Failed to load agent voices' },
      { resource: this.avatarsResource, message: 'Failed to load avatars' },
    ],
    create: (data) => this.adminService.createAgent(data),
    update: (id, data) => this.adminService.updateAgent(id, data),
    remove: (id) => this.adminService.deleteAgent(id),
  });

  readonly agents = this.agentsList.items;
  readonly scenarios = computed(() => safeResourceValue(this.scenariosResource, []));
  readonly personalities = computed(() => safeResourceValue(this.personalitiesResource, []));
  readonly voices = computed(() => safeResourceValue(this.voicesResource, []));
  readonly avatars = computed(() => safeResourceValue(this.avatarsResource, []));
  readonly scenarioNames = computed(() => buildNameLookup(this.scenarios()));
  readonly personalityNames = computed(() => buildNameLookup(this.personalities()));
  readonly voiceLabels = computed(() => buildVoiceLabelLookup(this.voices()));
  readonly isLoading = computed(
    () =>
      this.agentsList.isLoading() ||
      this.scenariosResource.isLoading() ||
      this.personalitiesResource.isLoading() ||
      this.voicesResource.isLoading() ||
      this.avatarsResource.isLoading(),
  );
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

  readonly createAgentForm = buildCreateAgentForm(this.fb, true);

  toggleCreateForm(): void {
    this.showCreateForm.set(!this.showCreateForm());
    if (!this.showCreateForm()) {
      this.createAgentForm.reset();
    }
  }

  createAgent(): void {
    if (!this.createAgentForm.valid) return;
    const payload = toAgentCreatePayload(this.createAgentForm, true);
    if (!payload) return;
    this.agentsList.create(payload, () => {
      this.createAgentForm.reset();
      this.showCreateForm.set(false);
    });
  }

  openEditDialog(agent: AgentResponse): void {
    const dialogData: EditAgentDialogData = {
      agent,
      scenarios: this.scenarios(),
      personalities: this.personalities(),
      voices: this.voices(),
      avatars: this.avatars(),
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
          this.agentsList.update(agent.id, result);
        }
      });
  }

  deleteAgent(agentId: string, name: string): void {
    this.agentsList.remove(agentId, `Are you sure you want to delete agent "${name}"?`);
  }
}
