import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import {
  EditPersonalityDialog,
  EditPersonalityDialogData,
  EditPersonalityDialogResult,
} from './edit-personality-dialog';

describe('EditPersonalityDialog', () => {
  let component: EditPersonalityDialog;
  let fixture: ComponentFixture<EditPersonalityDialog>;
  let dialogRefSpy: jasmine.SpyObj<
    MatDialogRef<EditPersonalityDialog, EditPersonalityDialogResult>
  >;

  const mockData: EditPersonalityDialogData = {
    personality: {
      id: 1,
      name: 'Curious',
      personality_description: 'Always asking questions',
      created_at: '2025-01-01T00:00:00Z',
    },
  };

  const getNameInput = (): HTMLInputElement =>
    fixture.nativeElement.querySelector('input') as HTMLInputElement;

  const getDescriptionTextarea = (): HTMLTextAreaElement =>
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
      imports: [EditPersonalityDialog],
      providers: [
        { provide: MatDialogRef, useValue: dialogRefSpy },
        { provide: MAT_DIALOG_DATA, useValue: mockData },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(EditPersonalityDialog);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create and render semantic form with personality data', () => {
    expect(component).toBeTruthy();
    expect(fixture.nativeElement.querySelector('form.dialog-form')).toBeTruthy();
    expect(getNameInput().value).toBe('Curious');
    expect(getDescriptionTextarea().value).toBe('Always asking questions');
  });

  it('should close dialog without result when Cancel is clicked', () => {
    getButtonByText('Cancel').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith();
  });

  it('should close dialog with updated model value when valid', () => {
    const nameInput = getNameInput();
    nameInput.value = 'Thoughtful';
    nameInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    getButtonByText('Save Changes').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith({
      name: 'Thoughtful',
      personality_description: 'Always asking questions',
    });
  });

  it('should show error and disable save when name is too short', () => {
    const nameInput = getNameInput();
    nameInput.value = 'A';
    nameInput.dispatchEvent(new Event('input'));
    nameInput.dispatchEvent(new Event('blur'));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('mat-error')?.textContent?.trim()).toBe(
      'Name must be at least 2 characters',
    );
    expect(getButtonByText('Save Changes').disabled).toBeTrue();
  });

  it('should show error and disable save when description is too short', () => {
    const textarea = getDescriptionTextarea();
    textarea.value = 'short';
    textarea.dispatchEvent(new Event('input'));
    textarea.dispatchEvent(new Event('blur'));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('mat-error')?.textContent?.trim()).toBe(
      'Description must be at least 10 characters',
    );
    expect(getButtonByText('Save Changes').disabled).toBeTrue();
  });
});
