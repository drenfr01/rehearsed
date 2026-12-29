import { Component, computed, input } from '@angular/core';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AgentResponse } from '@core/api';
import { Message } from '@core/models/chat-graph.model';
import { getAgentColorClass } from '@core/utils/agent-display-colors.util';
import { resolveAvatarUrl } from '@core/utils/gcs-uri.util';

export interface StudentStatus {
  agent: AgentResponse;
  messageCount: number;
  avatarUrl: string;
  colorClass: string;
}

@Component({
  selector: 'app-classroom-status',
  imports: [MatIconModule, MatTooltipModule],
  templateUrl: './classroom-status.html',
  styleUrl: './classroom-status.css',
})
export class ClassroomStatus {
  readonly messages = input<Message[]>([]);
  readonly agents = input<AgentResponse[]>([]);
  readonly isLoading = input<boolean>(false);
  readonly error = input<string>('');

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
      avatarUrl: resolveAvatarUrl(agent.avatar_gcs_uri),
      colorClass: getAgentColorClass(agent.display_text_color, 'student'),
    }));
  });
}
