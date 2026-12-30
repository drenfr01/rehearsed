import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { EditUserDialog, EditUserDialogData, EditUserDialogResult } from './edit-user-dialog';

describe('EditUserDialog', () => {
  let component: EditUserDialog;
  let fixture: ComponentFixture<EditUserDialog>;
  let dialogRefSpy: jasmine.SpyObj<MatDialogRef<EditUserDialog, EditUserDialogResult>>;

  const mockData: EditUserDialogData = {
    user: {
      id: 1,
      email: 'user@test.com',
      is_admin: false,
      is_approved: true,
      created_at: '2025-01-01',
    },
  };

  const getEmailInput = (): HTMLInputElement =>
    fixture.nativeElement.querySelector('input[type="email"]') as HTMLInputElement;

  const getToggleButton = (): HTMLButtonElement =>
    fixture.nativeElement.querySelector('button[role="switch"]') as HTMLButtonElement;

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
      imports: [EditUserDialog],
      providers: [
        { provide: MatDialogRef, useValue: dialogRefSpy },
        { provide: MAT_DIALOG_DATA, useValue: mockData },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(EditUserDialog);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create and render semantic form with user data', () => {
    expect(component).toBeTruthy();
    expect(fixture.nativeElement.querySelector('form.dialog-form')).toBeTruthy();
    expect(getEmailInput().value).toBe('user@test.com');
    expect(getToggleButton().getAttribute('aria-checked')).toBe('false');
  });

  it('should close dialog without result when Cancel is clicked', () => {
    getButtonByText('Cancel').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith();
  });

  it('should close dialog with updated model value after toggling admin status', () => {
    getToggleButton().click();
    fixture.detectChanges();

    expect(getToggleButton().getAttribute('aria-checked')).toBe('true');

    getButtonByText('Save Changes').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith({ email: 'user@test.com', is_admin: true });
  });

  it('should show error and disable save when email is invalid', () => {
    const input = getEmailInput();
    input.value = 'not-an-email';
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('blur'));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('mat-error')?.textContent?.trim()).toBe(
      'Please enter a valid email',
    );
    expect(getButtonByText('Save Changes').disabled).toBeTrue();
  });

  it('should show required error and disable save when email is empty', () => {
    const input = getEmailInput();
    input.value = '';
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('blur'));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('mat-error')?.textContent?.trim()).toBe(
      'Email is required',
    );
    expect(getButtonByText('Save Changes').disabled).toBeTrue();

    const formEl = fixture.nativeElement.querySelector('form') as HTMLFormElement;
    formEl.dispatchEvent(new Event('submit'));
    expect(dialogRefSpy.close).not.toHaveBeenCalled();
  });
});
