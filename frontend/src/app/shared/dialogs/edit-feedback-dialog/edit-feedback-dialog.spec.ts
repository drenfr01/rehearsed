import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import {
  EditFeedbackDialog,
  EditFeedbackDialogData,
  EditFeedbackDialogResult,
} from './edit-feedback-dialog';

describe('EditFeedbackDialog', () => {
  let component: EditFeedbackDialog;
  let fixture: ComponentFixture<EditFeedbackDialog>;
  let dialogRefSpy: jasmine.SpyObj<MatDialogRef<EditFeedbackDialog, EditFeedbackDialogResult>>;

  const mockData: EditFeedbackDialogData = {
    feedback: {
      id: 1,
      feedback_type: 'inline',
      scenario_id: 1,
      objective: 'obj',
      instructions: 'inst',
      constraints: 'con',
      context: 'ctx',
      output_format: 'fmt',
      created_at: '2025-01-01',
    },
    scenarios: [
      {
        id: 1,
        name: 'S1',
        description: 'd',
        overview: 'o',
        system_instructions: 'si',
        initial_prompt: 'ip',
        teaching_objectives: 'to',
      },
    ],
  };

  const getObjectiveTextarea = (): HTMLTextAreaElement =>
    fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;

  const getButtonByText = (text: string): HTMLButtonElement => {
    const buttons = Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    );
    const match = buttons.find((b) => b.textContent?.includes(text));
    if (!match) throw new Error(`Button "${text}" not found`);
    return match;
  };

  beforeEach(async () => {
    dialogRefSpy = jasmine.createSpyObj('MatDialogRef', ['close']);

    await TestBed.configureTestingModule({
      imports: [EditFeedbackDialog],
      providers: [
        { provide: MatDialogRef, useValue: dialogRefSpy },
        { provide: MAT_DIALOG_DATA, useValue: mockData },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(EditFeedbackDialog);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => {
    document.querySelectorAll('.cdk-overlay-container').forEach((el) => el.replaceChildren());
  });

  it('should create and render semantic form with initial feedback data', () => {
    expect(component).toBeTruthy();
    expect(fixture.nativeElement.querySelector('form.dialog-form')).toBeTruthy();
    expect(getObjectiveTextarea().value).toBe('obj');
  });

  it('should close dialog without result when Cancel is clicked', () => {
    getButtonByText('Cancel').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith();
  });

  it('should update feedback_type through mat-select DOM interaction', () => {
    const selects = Array.from(
      fixture.nativeElement.querySelectorAll('mat-select') as NodeListOf<HTMLElement>,
    );
    selects[0].click();
    fixture.detectChanges();

    const options = Array.from(document.querySelectorAll('mat-option') as NodeListOf<HTMLElement>);
    const summaryOption = options.find((el) => el.textContent?.includes('Summary Feedback'));
    expect(summaryOption).toBeTruthy();
    summaryOption!.click();
    fixture.detectChanges();

    getButtonByText('Save Changes').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith(
      jasmine.objectContaining({ feedback_type: 'summary' }),
    );
  });

  it('should show single required error and disable save when objective is cleared', () => {
    const textarea = getObjectiveTextarea();
    textarea.value = '';
    textarea.dispatchEvent(new Event('input'));
    textarea.dispatchEvent(new Event('blur'));
    fixture.detectChanges();

    const errors = Array.from(
      fixture.nativeElement.querySelectorAll('mat-error') as NodeListOf<HTMLElement>,
    ).map((el) => el.textContent?.trim());
    expect(errors).toEqual(['Objective is required']);
    expect(getButtonByText('Save Changes').disabled).toBeTrue();

    const formEl = fixture.nativeElement.querySelector('form') as HTMLFormElement;
    formEl.dispatchEvent(new Event('submit'));
    expect(dialogRefSpy.close).not.toHaveBeenCalled();
  });
});
