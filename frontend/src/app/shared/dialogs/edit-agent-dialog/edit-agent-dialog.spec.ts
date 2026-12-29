import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { EditAgentDialog, EditAgentDialogData, EditAgentDialogResult } from './edit-agent-dialog';

describe('EditAgentDialog', () => {
  let component: EditAgentDialog;
  let fixture: ComponentFixture<EditAgentDialog>;
  let dialogRefSpy: jasmine.SpyObj<MatDialogRef<EditAgentDialog, EditAgentDialogResult>>;

  const mockData: EditAgentDialogData = {
    agent: {
      id: 'a1',
      name: 'Alice',
      scenario_id: 1,
      agent_personality_id: 2,
      voice: 'Kore',
      display_text_color: 'teal',
      objective: 'teach',
      instructions: 'inst',
      constraints: 'con',
      context: 'ctx',
      created_at: '2025-01-01T00:00:00Z',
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
      {
        id: 2,
        name: 'S2',
        description: 'd2',
        overview: 'o2',
        system_instructions: 'si2',
        initial_prompt: 'ip2',
        teaching_objectives: 'to2',
      },
    ],
    personalities: [
      {
        id: 2,
        name: 'Curious',
        personality_description: 'desc',
        created_at: '2025-01-01T00:00:00Z',
      },
    ],
    voices: [{ id: 1, voice_name: 'Kore' }],
    avatars: [
      { id: 1, name: 'Ash', file_path: 'Ash.jpg' },
      { id: 2, name: 'Sage', file_path: 'Sage.jpg' },
    ],
  };

  const getNameInput = (): HTMLInputElement =>
    fixture.nativeElement.querySelector('input') as HTMLInputElement;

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
      imports: [EditAgentDialog],
      providers: [
        { provide: MatDialogRef, useValue: dialogRefSpy },
        { provide: MAT_DIALOG_DATA, useValue: mockData },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(EditAgentDialog);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  afterEach(() => {
    document.querySelectorAll('.cdk-overlay-container').forEach((el) => el.replaceChildren());
  });

  it('should create and render semantic form with initial agent data', () => {
    expect(component).toBeTruthy();
    expect(fixture.nativeElement.querySelector('form.dialog-form')).toBeTruthy();
    expect(getNameInput().value).toBe('Alice');
  });

  it('should close dialog without result when Cancel is clicked', () => {
    getButtonByText('Cancel').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith();
  });

  it('should close dialog with updated values when Save Changes is clicked', () => {
    const nameInput = getNameInput();
    nameInput.value = 'Maya';
    nameInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    getButtonByText('Save Changes').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith(
      jasmine.objectContaining({ name: 'Maya', scenario_id: 1, agent_personality_id: 2 }),
    );
  });

  it('should update scenario_id through mat-select DOM interaction', () => {
    const selects = Array.from(
      fixture.nativeElement.querySelectorAll('mat-select') as NodeListOf<HTMLElement>,
    );
    selects[0].click();
    fixture.detectChanges();

    const options = Array.from(document.querySelectorAll('mat-option') as NodeListOf<HTMLElement>);
    const s2Option = options.find((el) => el.textContent?.includes('S2'));
    expect(s2Option).toBeTruthy();
    s2Option!.click();
    fixture.detectChanges();

    getButtonByText('Save Changes').click();
    expect(dialogRefSpy.close).toHaveBeenCalledWith(jasmine.objectContaining({ scenario_id: 2 }));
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
