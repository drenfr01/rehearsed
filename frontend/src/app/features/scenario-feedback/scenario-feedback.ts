import { Component, inject } from '@angular/core';
import { ChatGraphService } from '../../core/services/chat-graph.service';
import { FeedbackDisplay } from '../../shared/feedback-display/feedback-display';

@Component({
  selector: 'app-scenario-feedback',
  imports: [FeedbackDisplay],
  templateUrl: './scenario-feedback.html',
  styleUrl: './scenario-feedback.css',
})
export class ScenarioFeedback {
  private readonly chatGraphService = inject(ChatGraphService);

  protected readonly summaryFeedback = this.chatGraphService.loadedSummaryFeedback;
}
