import { ComponentFixture, TestBed } from '@angular/core/testing';
import { SummaryFeedbackResponse } from '../../core/models/chat-graph.model';
import { FeedbackDisplay } from './feedback-display';

describe('FeedbackDisplay', () => {
  let fixture: ComponentFixture<FeedbackDisplay>;

  const structuredFeedback: SummaryFeedbackResponse = {
    lesson_summary: 'Covered **linear equations**.',
    key_moments: 'Students noticed the slope.',
    overall_feedback: 'Strong pacing.',
    your_strengths: 'Clear questioning.',
    areas_for_growth: 'Allow more wait time.',
    next_steps: 'Try a warm-up graph.',
    celebration: 'Great rapport!',
  };

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [FeedbackDisplay],
    }).compileComponents();

    fixture = TestBed.createComponent(FeedbackDisplay);
  });

  it('shows fallback message when feedbackData is null', () => {
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('No feedback available yet.');
  });

  it('renders plain markdown string feedback', () => {
    fixture.componentRef.setInput('feedbackData', 'Hello **world**');
    fixture.detectChanges();

    const strong = fixture.nativeElement.querySelector('strong') as HTMLElement | null;
    expect(strong?.textContent).toBe('world');
  });

  it('renders structured feedback sections', () => {
    fixture.componentRef.setInput('feedbackData', structuredFeedback);
    fixture.detectChanges();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Lesson Summary');
    expect(text).toContain('Key Moments');
    expect(text).toContain('Overall Feedback');
    expect(text).toContain('Your Strengths');
    expect(text).toContain('Areas for Growth');
    expect(text).toContain('Next Steps');
    expect(text).toContain('Celebration');
    const strong = fixture.nativeElement.querySelector('strong') as HTMLElement | null;
    expect(strong?.textContent).toBe('linear equations');
  });
});
