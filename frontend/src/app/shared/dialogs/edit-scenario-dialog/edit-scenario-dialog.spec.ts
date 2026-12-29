import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import {
  EditScenarioDialog,
  EditScenarioDialogData,
  EditScenarioDialogResult,
} from './edit-scenario-dialog';

describe('EditScenarioDialog', () => {
  let component: EditScenarioDialog;
  let fixture: ComponentFixture<EditScenarioDialog>;
  let dialogRefSpy: jasmine.SpyObj<MatDialogRef<EditScenarioDialog, EditScenarioDialogResult>>;

  const mockData: EditScenarioDialogData = {
    scenario: {
      id: 1,
      name: 'Test Scenario',
      description: 'A test scenario description',
      overview: 'Scenario overview text',
      system_instructions: 'System instructions here',
      initial_prompt: 'Hello class',
      teaching_objectives: 'Learn testing',
    },
  };

  const getNameInput = (): HTMLInputElement =>
    fixture.nativeElement.querySelector('input') as HTMLInputElement;

  const getTextareas = (): HTMLTextAreaElement[] =>
    Array.from(
      fixture.nativeElement.querySelectorAll('textarea') as NodeListOf<HTMLTextAreaElement>,
    );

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
      imports: [EditScenarioDialog],
      providers: [
        { provide: MatDialogRef, useValue: dialogRefSpy },
        { provide: MAT_DIALOG_DATA, useValue: mockData },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(EditScenarioDialog);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create and render semantic form with scenario data', () => {
    expect(component).toBeTruthy();
    expect(fixture.nativeElement.querySelector('form.dialog-form')).toBeTruthy();
    expect(getNameInput().value).toBe('Test Scenario');
    const textareas = getTextareas();
    expect(textareas[0].value).toBe('A test scenario description');
    expect(textareas[1].value).toBe('Scenario overview text');
    expect(textareas[3].value).toBe('Hello class');
  });

  it('should close dialog without result when Cancel is clicked', () => {
    getButtonByText('Cancel').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith();
  });

  it('should close dialog with updated model value when valid', () => {
    const nameInput = getNameInput();
    nameInput.value = 'Updated Scenario';
    nameInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    getButtonByText('Save Changes').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith(
      jasmine.objectContaining({ name: 'Updated Scenario' }),
    );
  });

  it('should show error and disable save when name is cleared', () => {
    const nameInput = getNameInput();
    nameInput.value = '';
    nameInput.dispatchEvent(new Event('input'));
    nameInput.dispatchEvent(new Event('blur'));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('mat-error')?.textContent?.trim()).toBe(
      'Name is required',
    );
    expect(getButtonByText('Save Changes').disabled).toBeTrue();

    const formEl = fixture.nativeElement.querySelector('form') as HTMLFormElement;
    formEl.dispatchEvent(new Event('submit'));
    expect(dialogRefSpy.close).not.toHaveBeenCalled();
  });
});
