import { Component, inject, signal } from '@angular/core';
import { form, FormField, minLength, required } from '@angular/forms/signals';
import { MatDialogModule, MatDialogRef, MAT_DIALOG_DATA } from '@angular/material/dialog';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatIconModule } from '@angular/material/icon';
import { MatSelectModule } from '@angular/material/select';
import {
  AgentPersonalityResponse,
  AgentResponse,
  AgentUpdate,
  AgentVoiceResponse,
  AvatarResponse,
  ScenarioAdminResponse,
  ScenarioWithOwnerResponse,
} from '@core/api';
import { AGENT_DISPLAY_COLORS } from '@core/utils/agent-display-colors.util';

export interface EditAgentDialogData {
  agent: AgentResponse;
  scenarios: readonly (ScenarioAdminResponse | ScenarioWithOwnerResponse)[];
  personalities: readonly AgentPersonalityResponse[];
  voices: readonly AgentVoiceResponse[];
  avatars?: readonly AvatarResponse[];
}

export type EditAgentDialogResult = AgentUpdate;

interface EditAgentFormModel {
  name: string;
  scenario_id: number;
  agent_personality_id: number;
  voice: string;
  display_text_color: string;
  avatar_gcs_uri: string;
  objective: string;
  instructions: string;
  constraints: string;
  context: string;
}

@Component({
  selector: 'app-edit-agent-dialog',
  imports: [
    FormField,
    MatDialogModule,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatIconModule,
    MatSelectModule,
  ],
  templateUrl: './edit-agent-dialog.html',
})
export class EditAgentDialog {
  private readonly dialogRef = inject(MatDialogRef<EditAgentDialog, EditAgentDialogResult>);
  protected readonly data: EditAgentDialogData = inject(MAT_DIALOG_DATA);

  protected readonly displayColors = AGENT_DISPLAY_COLORS;

  private readonly model = signal<EditAgentFormModel>({
    name: this.data.agent.name,
    scenario_id: this.data.agent.scenario_id,
    agent_personality_id: this.data.agent.agent_personality_id,
    voice: this.data.agent.voice || '',
    display_text_color: this.data.agent.display_text_color || '',
    avatar_gcs_uri: this.data.agent.avatar_gcs_uri || '',
    objective: this.data.agent.objective || '',
    instructions: this.data.agent.instructions || '',
    constraints: this.data.agent.constraints || '',
    context: this.data.agent.context || '',
  });

  protected readonly editForm = form(this.model, (s) => {
    required(s.name, { message: 'Name is required' });
    minLength(s.name, 2, { message: 'Name must be at least 2 characters' });
    required(s.scenario_id, { message: 'Scenario is required' });
    required(s.agent_personality_id, { message: 'Personality is required' });
  });

  protected onCancel(): void {
    this.dialogRef.close();
  }

  protected onSave(): void {
    if (this.editForm().valid()) {
      this.dialogRef.close(this.model());
    }
  }
}
