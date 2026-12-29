import {
  Component,
  computed,
  DestroyRef,
  effect,
  inject,
  linkedSignal,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterModule } from '@angular/router';
import { FormsModule } from '@angular/forms';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatDividerModule } from '@angular/material/divider';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { AgentLlmConfigResponse, AgentType, ThinkingLevel } from '@core/api';
import { LlmConfigService } from '@core/services/llm-config.service';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue } from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';

interface AgentConfigRow {
  agent_type: AgentType;
  label: string;
  description: string;
  icon: string;
  selectedModelId: number | null;
  selectedThinkingLevel: ThinkingLevel;
}

interface AgentConfigDisplayRow extends AgentConfigRow {
  allowedThinkingLevels: readonly ThinkingLevel[];
}

const DEFAULT_THINKING_LEVELS: readonly ThinkingLevel[] = ['low'];

const AGENT_TYPES: readonly AgentType[] = [
  'student_agent',
  'student_choice_agent',
  'voice_ingress',
  'inline_feedback',
  'summary_feedback',
];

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
  styleUrl: './admin-app-config.css',
})
export class AdminAppConfig {
  private readonly llmConfigService = inject(LlmConfigService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly snackBar = inject(MatSnackBar);

  private readonly modelsResource = this.llmConfigService.createLlmModelsResource();
  private readonly configsResource = this.llmConfigService.createAgentLlmConfigsResource();
  private loadErrorShown = false;

  readonly llmModels = computed(() => safeResourceValue(this.modelsResource, []));
  readonly isLoading = computed(
    () => this.modelsResource.isLoading() || this.configsResource.isLoading(),
  );
  readonly savingAgentType = signal<AgentType | null>(null);

  readonly agentRows = linkedSignal<AgentLlmConfigResponse[] | null, AgentConfigRow[]>({
    source: () =>
      this.configsResource.status() === 'resolved' ? this.configsResource.value() : null,
    computation: (configs) => (configs === null ? [] : this.buildRows(configs)),
  });

  readonly allowedThinkingLevelsByModel = computed<ReadonlyMap<number, readonly ThinkingLevel[]>>(
    () => new Map(this.llmModels().map((m) => [m.id, m.allowed_thinking_levels])),
  );

  readonly displayRows = computed<AgentConfigDisplayRow[]>(() => {
    const levelsByModel = this.allowedThinkingLevelsByModel();
    return this.agentRows().map((row) => ({
      ...row,
      allowedThinkingLevels:
        row.selectedModelId === null
          ? DEFAULT_THINKING_LEVELS
          : (levelsByModel.get(row.selectedModelId) ?? DEFAULT_THINKING_LEVELS),
    }));
  });

  constructor() {
    effect(() => {
      const error = this.modelsResource.error() ?? this.configsResource.error();
      if (error && !this.loadErrorShown) {
        this.loadErrorShown = true;
        console.error('Failed to load LLM config', error);
        this.snackBar.open('Failed to load LLM configuration', 'Close', { duration: 3000 });
      } else if (!error) {
        this.loadErrorShown = false;
      }
    });
  }

  private buildRows(configs: AgentLlmConfigResponse[]): AgentConfigRow[] {
    const configMap = new Map(configs.map((c) => [c.agent_type, c]));
    return AGENT_TYPES.map((t) => ({
      agent_type: t,
      label: AGENT_LABELS[t].label,
      description: AGENT_LABELS[t].description,
      icon: AGENT_LABELS[t].icon,
      selectedModelId: configMap.get(t)?.llm_model_id ?? null,
      selectedThinkingLevel: configMap.get(t)?.thinking_level ?? 'low',
    }));
  }

  private updateRow(agentType: AgentType, modelId: number | null, thinkingLevel: ThinkingLevel) {
    this.agentRows.update((rows) =>
      rows.map((r) =>
        r.agent_type === agentType
          ? { ...r, selectedModelId: modelId, selectedThinkingLevel: thinkingLevel }
          : r,
      ),
    );
  }

  private persistConfig(row: AgentConfigRow, modelId: number, thinkingLevel: ThinkingLevel) {
    const previousModelId = row.selectedModelId;
    const previousThinkingLevel = row.selectedThinkingLevel;

    this.savingAgentType.set(row.agent_type);
    this.updateRow(row.agent_type, modelId, thinkingLevel);

    this.llmConfigService
      .updateAgentLlmConfig({
        agent_type: row.agent_type,
        llm_model_id: modelId,
        thinking_level: thinkingLevel,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updated) => {
          this.updateRow(row.agent_type, updated.llm_model_id, updated.thinking_level);
          this.snackBar.open(
            `${row.label} updated to ${updated.llm_model_name} (${updated.thinking_level})`,
            'Close',
            { duration: 3000 },
          );
          this.savingAgentType.set(null);
        },
        error: (error: unknown) => {
          console.error('Failed to update LLM config', error);
          this.updateRow(row.agent_type, previousModelId, previousThinkingLevel);
          const errorMessage = extractHttpErrorMessage(error, 'Failed to update LLM configuration');
          this.snackBar.open(errorMessage, 'Close', { duration: 5000 });
          this.savingAgentType.set(null);
        },
      });
  }

  onModelChange(row: AgentConfigRow, newModelId: number) {
    const allowed = this.allowedThinkingLevelsByModel().get(newModelId) ?? DEFAULT_THINKING_LEVELS;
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
