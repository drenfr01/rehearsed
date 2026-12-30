import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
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
import { AgentLlmConfigResponse, AgentType, LlmModelResponse, ThinkingLevel } from '@core/api';
import { LlmConfigService } from '@core/services/llm-config.service';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import {
  connectResourceErrorToasts,
  safeResourceValue,
  updateResourceValue,
} from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';

interface AgentConfigDisplayRow {
  agent_type: AgentType;
  label: string;
  description: string;
  icon: string;
  selectedModelId: number | null;
  selectedThinkingLevel: ThinkingLevel;
  availableModels: readonly LlmModelResponse[];
  allowedThinkingLevels: readonly ThinkingLevel[];
  supportsThinking: boolean;
}

const DEFAULT_THINKING_LEVELS: readonly ThinkingLevel[] = ['low'];

const AGENT_TYPES: readonly AgentType[] = [
  'student_agent',
  'student_choice_agent',
  'voice_ingress',
  'inline_feedback',
  'summary_feedback',
  'gemini_live',
  'tts',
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
  gemini_live: {
    label: '1-on-1 Live Voice',
    description: 'Powers real-time bidirectional voice conversations with a single student',
    icon: 'record_voice_over',
  },
  tts: {
    label: 'Classroom TTS',
    description:
      'Synthesizes student speech (Flash Lite for lowest latency, Flash for richer acting)',
    icon: 'graphic_eq',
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

  readonly llmModels = computed(() => safeResourceValue(this.modelsResource, []));
  readonly isLoading = computed(
    () => this.modelsResource.isLoading() || this.configsResource.isLoading(),
  );
  readonly savingAgentTypes = signal<ReadonlySet<AgentType>>(new Set());

  readonly allowedThinkingLevelsByModel = computed<ReadonlyMap<number, readonly ThinkingLevel[]>>(
    () => new Map(this.llmModels().map((m) => [m.id, m.allowed_thinking_levels])),
  );

  readonly displayRows = computed<AgentConfigDisplayRow[]>(() => {
    if (!this.configsResource.hasValue()) return [];
    const configMap = new Map(this.configsResource.value().map((c) => [c.agent_type, c]));
    const levelsByModel = this.allowedThinkingLevelsByModel();
    const allModels = this.llmModels();

    return AGENT_TYPES.map((agentType) => {
      const config = configMap.get(agentType);
      const selectedModelId = config?.llm_model_id ?? null;
      const availableModels = allModels.filter((model) =>
        model.allowed_agent_types?.length ? model.allowed_agent_types.includes(agentType) : true,
      );
      return {
        agent_type: agentType,
        ...AGENT_LABELS[agentType],
        selectedModelId,
        selectedThinkingLevel: config?.thinking_level ?? 'low',
        availableModels,
        allowedThinkingLevels:
          selectedModelId === null
            ? DEFAULT_THINKING_LEVELS
            : (levelsByModel.get(selectedModelId) ?? DEFAULT_THINKING_LEVELS),
        supportsThinking: agentType !== 'tts',
      };
    });
  });

  constructor() {
    connectResourceErrorToasts([
      { resource: this.modelsResource, message: 'Failed to load LLM configuration' },
      { resource: this.configsResource, message: 'Failed to load LLM configuration' },
    ]);
  }

  private setSaving(agentType: AgentType, saving: boolean): void {
    this.savingAgentTypes.update((current) => {
      const next = new Set(current);
      if (saving) {
        next.add(agentType);
      } else {
        next.delete(agentType);
      }
      return next;
    });
  }

  private upsertConfig(entry: AgentLlmConfigResponse): void {
    updateResourceValue(this.configsResource, (configs) => {
      const exists = configs.some((c) => c.agent_type === entry.agent_type);
      return exists
        ? configs.map((c) => (c.agent_type === entry.agent_type ? entry : c))
        : [...configs, entry];
    });
  }

  private restoreConfig(agentType: AgentType, previous: AgentLlmConfigResponse | undefined): void {
    if (previous) {
      this.upsertConfig(previous);
      return;
    }
    updateResourceValue(this.configsResource, (configs) =>
      configs.filter((c) => c.agent_type !== agentType),
    );
  }

  private persistConfig(
    row: AgentConfigDisplayRow,
    modelId: number,
    thinkingLevel: ThinkingLevel,
  ): void {
    const previousEntry = safeResourceValue(this.configsResource, []).find(
      (c) => c.agent_type === row.agent_type,
    );
    const modelName = this.llmModels().find((m) => m.id === modelId)?.name ?? '';

    this.setSaving(row.agent_type, true);
    this.upsertConfig({
      agent_type: row.agent_type,
      llm_model_id: modelId,
      llm_model_name: modelName,
      thinking_level: thinkingLevel,
    });

    this.llmConfigService
      .updateAgentLlmConfig({
        agent_type: row.agent_type,
        llm_model_id: modelId,
        thinking_level: thinkingLevel,
      })
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updated) => {
          this.upsertConfig(updated);
          const suffix = row.supportsThinking ? ` (${updated.thinking_level})` : '';
          this.snackBar.open(
            `${row.label} updated to ${updated.llm_model_name}${suffix}`,
            'Close',
            {
              duration: 3000,
            },
          );
          this.setSaving(row.agent_type, false);
        },
        error: (error: unknown) => {
          console.error('Failed to update LLM config', error);
          this.restoreConfig(row.agent_type, previousEntry);
          this.snackBar.open(
            extractHttpErrorMessage(error, 'Failed to update LLM configuration'),
            'Close',
            { duration: 5000 },
          );
          this.setSaving(row.agent_type, false);
        },
      });
  }

  onModelChange(row: AgentConfigDisplayRow, newModelId: number): void {
    const allowed = this.allowedThinkingLevelsByModel().get(newModelId) ?? DEFAULT_THINKING_LEVELS;
    const nextLevel = allowed.includes(row.selectedThinkingLevel)
      ? row.selectedThinkingLevel
      : allowed[0];
    this.persistConfig(row, newModelId, nextLevel);
  }

  onThinkingLevelChange(row: AgentConfigDisplayRow, newLevel: ThinkingLevel): void {
    if (row.selectedModelId === null) return;
    this.persistConfig(row, row.selectedModelId, newLevel);
  }
}
