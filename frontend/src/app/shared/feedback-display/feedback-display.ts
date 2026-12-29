import { Component, computed, inject, input } from '@angular/core';
import { MatCardModule } from '@angular/material/card';
import { DomSanitizer, SafeHtml } from '@angular/platform-browser';
import { marked } from 'marked';
import { SummaryFeedbackResponse } from '../../core/models/chat-graph.model';

@Component({
  selector: 'app-feedback-display',
  imports: [MatCardModule],
  templateUrl: './feedback-display.html',
  styleUrl: './feedback-display.css',
})
export class FeedbackDisplay {
  private readonly sanitizer = inject(DomSanitizer);

  readonly feedbackData = input<SummaryFeedbackResponse | string | null>(null);

  protected readonly isStructuredFeedback = computed<boolean>(() => {
    const feedback = this.feedbackData();
    return typeof feedback === 'object' && feedback !== null;
  });

  protected readonly structuredFeedback = computed<SummaryFeedbackResponse | null>(() => {
    const feedback = this.feedbackData();
    if (typeof feedback === 'object' && feedback !== null) {
      return feedback;
    }
    return null;
  });

  protected readonly summaryFeedbackHtml = computed<SafeHtml>(() => {
    const feedback = this.feedbackData();
    if (!feedback) {
      return this.sanitizer.sanitize(1, '<p>No feedback available yet.</p>') || '';
    }
    if (typeof feedback === 'string') {
      const htmlContent = marked.parse(feedback, { async: false });
      return this.sanitizer.sanitize(1, htmlContent) || '';
    }
    return '';
  });

  protected markdownToHtml(text: string): SafeHtml {
    if (!text) return '';
    const htmlContent = marked.parse(text, { async: false });
    return this.sanitizer.sanitize(1, htmlContent) || '';
  }
}
