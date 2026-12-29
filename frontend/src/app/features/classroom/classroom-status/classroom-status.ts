import { Component, computed, inject, input } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AgentResponse } from '@core/api';
import { Message } from '@core/models/chat-graph.model';
import { ScenarioService } from '@core/services/scenario.service';
import { gcsUriToHttpUrl } from '@core/utils/gcs-uri.util';
import { safeResourceValue } from '@core/utils/resource.util';

export interface StudentStatus {
  agent: AgentResponse;
  messageCount: number;
}

@Component({
  selector: 'app-classroom-status',
  imports: [MatIconModule, MatTooltipModule],
  templateUrl: './classroom-status.html',
  styleUrl: './classroom-status.css',
})
export class ClassroomStatus {
  private readonly scenarioService = inject(ScenarioService);

  messages = input<Message[]>([]);

  private readonly currentScenarioId = computed(
    () => this.scenarioService.loadedCurrentScenario()?.id ?? null,
  );
  private readonly agentsResource = this.scenarioService.createAgentsByScenarioResource(
    this.currentScenarioId,
  );

  protected readonly agents = computed(() => safeResourceValue(this.agentsResource, []));
  protected readonly isLoading = this.agentsResource.isLoading;
  protected readonly error = computed(() => {
    if (this.currentScenarioId() === null) return 'No scenario selected';
    return this.agentsResource.error() ? 'Failed to load students' : '';
  });

  protected readonly studentMessageCounts = computed(() => {
    const counts = new Map<string, number>();
    for (const message of this.messages()) {
      if (message.role === 'assistant' && message.student_name) {
        const current = counts.get(message.student_name) || 0;
        counts.set(message.student_name, current + 1);
      }
    }
    return counts;
  });

  protected readonly studentStatuses = computed<StudentStatus[]>(() => {
    const counts = this.studentMessageCounts();
    return this.agents().map((agent) => ({
      agent,
      messageCount: counts.get(agent.name) || 0,
    }));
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

  getColorClass(displayTextColor: string | undefined): string {
    if (!displayTextColor) {
      return 'student-teal';
    }

    const colorMap: Record<string, string> = {
      teal: 'student-teal',
      'light purple': 'student-light-purple',
      'dark purple': 'student-dark-purple',
      mustard: 'student-mustard',
      'light blue': 'student-light-blue',
      coral: 'student-coral',
    };

    return colorMap[displayTextColor.toLowerCase()] || 'student-teal';
  }
}
