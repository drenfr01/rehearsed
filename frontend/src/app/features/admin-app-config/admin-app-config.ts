import {
  Component,
  DestroyRef,
  inject,
  OnInit,
  signal,
  ChangeDetectionStrategy,
} from '@angular/core';

import { RouterModule } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatDividerModule } from '@angular/material/divider';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { LoadingSpinner } from '../../shared/loading-spinner/loading-spinner';
import { LlmConfigService } from '../../core/services/llm-config.service';
import {
  AgentLlmConfig,
  AgentType,
  LlmModel,
  ThinkingLevel,
} from '../../core/models/llm-config.model';
import { forkJoin } from 'rxjs';

interface AgentConfigRow {
  agent_type: AgentType;
  label: string;
  description: string;
  icon: string;
  selectedModelId: number | null;
  selectedThinkingLevel: ThinkingLevel;
}

const AGENT_LABELS: Record<AgentType, { label: string; description: string; icon: string }> = {
  student_agent: {
    label: 'Student Agent',
    description: 'Generates student responses in the classroom simulation',
    icon: 'school',
  },
  student_choice_agent: {
    label: 'Student Choice Agent',
    description: 'Selects which student responds to the teacher',
    icon: 'how_to_reg',
  },
  voice_ingress: {
    label: 'Voice Ingress',
    description: 'Transcribes and routes recorded teacher voice turns',
    icon: 'mic',
  },
  inline_feedback: {
    label: 'Inline Feedback',
    description: 'Provides real-time coaching feedback after each exchange',
    icon: 'rate_review',
  },
  summary_feedback: {
    label: 'Summary Feedback',
    description: 'Generates the end-of-lesson summary report',
    icon: 'summarize',
  },
};

@Component({
  selector: 'app-admin-app-config',
  imports: [
    RouterModule,
    FormsModule,
    MatCardModule,
    MatButtonModule,
    MatDividerModule,
    MatIconModule,
    MatFormFieldModule,
    MatSelectModule,
    MatSnackBarModule,
    LoadingSpinner,
  ],
  templateUrl: './admin-app-config.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrl: './admin-app-config.css',
})
export class AdminAppConfig implements OnInit {
  private llmConfigService = inject(LlmConfigService);
  private destroyRef = inject(DestroyRef);
  private snackBar = inject(MatSnackBar);

  llmModels = signal<LlmModel[]>([]);
  agentRows = signal<AgentConfigRow[]>([]);
  isLoading = signal(false);
  savingAgentType = signal<AgentType | null>(null);

  ngOnInit() {
    this.loadData();
  }

  loadData() {
    this.isLoading.set(true);
    const subscription = forkJoin({
      models: this.llmConfigService.getLlmModels(),
      configs: this.llmConfigService.getAgentLlmConfigs(),
    }).subscribe({
      next: ({ models, configs }) => {
        this.llmModels.set(models);
        this.buildRows(configs);
        this.isLoading.set(false);
      },
      error: (error) => {
        console.error('Failed to load LLM config', error);
        this.snackBar.open('Failed to load LLM configuration', 'Close', { duration: 3000 });
        this.isLoading.set(false);
      },
    });
    this.destroyRef.onDestroy(() => subscription.unsubscribe());
  }

  getAllowedThinkingLevels(modelId: number | null): ThinkingLevel[] {
    if (modelId === null) return ['low'];
    return this.llmModels().find((m) => m.id === modelId)?.allowed_thinking_levels ?? ['low'];
  }

  private buildRows(configs: AgentLlmConfig[]) {
    const configMap = new Map(configs.map((c) => [c.agent_type, c]));
    const agentTypes: AgentType[] = [
      'student_agent',
      'student_choice_agent',
      'voice_ingress',
      'inline_feedback',
      'summary_feedback',
    ];
    this.agentRows.set(
      agentTypes.map((t) => ({
        agent_type: t,
        label: AGENT_LABELS[t].label,
        description: AGENT_LABELS[t].description,
        icon: AGENT_LABELS[t].icon,
        selectedModelId: configMap.get(t)?.llm_model_id ?? null,
        selectedThinkingLevel: configMap.get(t)?.thinking_level ?? 'low',
      })),
    );
  }

  private persistConfig(row: AgentConfigRow, modelId: number, thinkingLevel: ThinkingLevel) {
    this.savingAgentType.set(row.agent_type);
    const subscription = this.llmConfigService
      .updateAgentLlmConfig({
        agent_type: row.agent_type,
        llm_model_id: modelId,
        thinking_level: thinkingLevel,
      })
      .subscribe({
        next: (updated) => {
          row.selectedModelId = updated.llm_model_id;
          row.selectedThinkingLevel = updated.thinking_level;
          this.snackBar.open(
            `${row.label} updated to ${updated.llm_model_name} (${updated.thinking_level})`,
            'Close',
            { duration: 3000 },
          );
          this.savingAgentType.set(null);
        },
        error: (error) => {
          console.error('Failed to update LLM config', error);
          const errorMessage = error.error?.detail || 'Failed to update LLM configuration';
          this.snackBar.open(errorMessage, 'Close', { duration: 5000 });
          this.savingAgentType.set(null);
        },
      });
    this.destroyRef.onDestroy(() => subscription.unsubscribe());
  }

  onModelChange(row: AgentConfigRow, newModelId: number) {
    const allowed = this.getAllowedThinkingLevels(newModelId);
    const nextLevel = allowed.includes(row.selectedThinkingLevel)
      ? row.selectedThinkingLevel
      : allowed[0];
    this.persistConfig(row, newModelId, nextLevel);
  }

  onThinkingLevelChange(row: AgentConfigRow, newLevel: ThinkingLevel) {
    if (row.selectedModelId === null) return;
    this.persistConfig(row, row.selectedModelId, newLevel);
  }
}
