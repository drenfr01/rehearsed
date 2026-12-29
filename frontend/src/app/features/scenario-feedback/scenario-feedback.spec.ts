import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { SummaryFeedbackResponse } from '../../core/models/chat-graph.model';
import { ChatGraphService } from '../../core/services/chat-graph.service';
import { ScenarioFeedback } from './scenario-feedback';

describe('ScenarioFeedback', () => {
  let fixture: ComponentFixture<ScenarioFeedback>;
  let summaryFeedbackSig: ReturnType<typeof signal<SummaryFeedbackResponse | string>>;

  beforeEach(async () => {
    summaryFeedbackSig = signal<SummaryFeedbackResponse | string>('');
    const chatGraphSpy = jasmine.createSpyObj<ChatGraphService>('ChatGraphService', [], {
      loadedSummaryFeedback: summaryFeedbackSig.asReadonly(),
    });

    await TestBed.configureTestingModule({
      imports: [ScenarioFeedback],
      providers: [{ provide: ChatGraphService, useValue: chatGraphSpy }],
    }).compileComponents();

    fixture = TestBed.createComponent(ScenarioFeedback);
    fixture.detectChanges();
  });

  it('passes loaded summary feedback into app-feedback-display', () => {
    expect(fixture.nativeElement.querySelector('app-feedback-display')).toBeTruthy();
    expect(fixture.nativeElement.textContent).toContain('No feedback available yet.');

    summaryFeedbackSig.set('Great **lesson**!');
    fixture.detectChanges();

    const strong = fixture.nativeElement.querySelector('strong') as HTMLElement | null;
    expect(strong?.textContent).toBe('lesson');
  });
});
