import { TestBed } from '@angular/core/testing';
import { WhiteboardCommand } from '@core/models/whiteboard.model';
import { WhiteboardToolbarComponent } from './whiteboard-toolbar.component';

describe('WhiteboardToolbarComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [WhiteboardToolbarComponent],
    }).compileComponents();
  });

  it('updates tool and pen color models and exposes trimmed labelText', () => {
    const fixture = TestBed.createComponent(WhiteboardToolbarComponent);
    fixture.detectChanges();
    const host = fixture.nativeElement as HTMLElement;
    const component = fixture.componentInstance;

    const pinBtn = Array.from(host.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Pin'),
    ) as HTMLButtonElement;
    pinBtn.click();
    fixture.detectChanges();
    expect(component.activeTool()).toBe('pin');

    const coralSwatch = host.querySelector(
      'button[aria-label="Select Coral pen color"]',
    ) as HTMLButtonElement;
    coralSwatch.click();
    fixture.detectChanges();
    expect(component.activeTool()).toBe('pen');
    expect(component.activePenColor()).toBe('#e11d48');

    const labelInput = host.querySelector(
      'input[aria-label="Stamp or element label"]',
    ) as HTMLInputElement;
    labelInput.value = '  Groups  ';
    labelInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(component.labelText()).toBe('Groups');

    fixture.destroy();
  });

  it('disables form controls when disabled input is true and emits history commands', () => {
    const fixture = TestBed.createComponent(WhiteboardToolbarComponent);
    fixture.componentRef.setInput('disabled', true);
    fixture.detectChanges();

    const host = fixture.nativeElement as HTMLElement;
    const labelInput = host.querySelector(
      'input[aria-label="Stamp or element label"]',
    ) as HTMLInputElement;
    expect(labelInput.disabled).toBeTrue();

    fixture.componentRef.setInput('disabled', false);
    fixture.componentRef.setInput('canUndo', true);
    fixture.componentRef.setInput('canRedo', true);
    fixture.componentRef.setInput('boardVersion', 7);
    fixture.detectChanges();

    expect(labelInput.disabled).toBeFalse();
    expect(host.querySelector('[data-testid="whiteboard-version"]')?.textContent).toContain('v7');

    const actions: WhiteboardCommand[] = [];
    fixture.componentInstance.action.subscribe((cmd) => actions.push(cmd));
    (
      host.querySelector('button[aria-label="Undo whiteboard action"]') as HTMLButtonElement
    ).click();
    (
      host.querySelector('button[aria-label="Redo whiteboard action"]') as HTMLButtonElement
    ).click();
    (host.querySelector('button[aria-label="Clear whiteboard"]') as HTMLButtonElement).click();

    expect(actions).toEqual([{ type: 'undo' }, { type: 'redo' }, { type: 'clearBoard' }]);
    fixture.destroy();
  });

  it('emits commands for empty groups, boxes, notes, arrays, and number lines', () => {
    const fixture = TestBed.createComponent(WhiteboardToolbarComponent);
    fixture.detectChanges();
    const host = fixture.nativeElement as HTMLElement;

    const actions: WhiteboardCommand[] = [];
    fixture.componentInstance.action.subscribe((cmd) => actions.push(cmd));

    const labelInput = host.querySelector(
      'input[aria-label="Stamp or element label"]',
    ) as HTMLInputElement;
    const countInput = host.querySelector(
      'input[aria-label="Equal group item count"]',
    ) as HTMLInputElement;
    const noteInput = host.querySelector('input[aria-label="Note text"]') as HTMLInputElement;
    const rowsInput = host.querySelector('input[aria-label="Array rows"]') as HTMLInputElement;
    const colsInput = host.querySelector('input[aria-label="Array columns"]') as HTMLInputElement;
    const minInput = host.querySelector(
      'input[aria-label="Number line minimum"]',
    ) as HTMLInputElement;
    const maxInput = host.querySelector(
      'input[aria-label="Number line maximum"]',
    ) as HTMLInputElement;
    const marksInput = host.querySelector(
      'input[aria-label="Number line marked values"]',
    ) as HTMLInputElement;

    labelInput.value = 'Model';
    labelInput.dispatchEvent(new Event('input'));
    countInput.value = '0';
    countInput.dispatchEvent(new Event('input'));
    noteInput.value = '2 + 2 = 4';
    noteInput.dispatchEvent(new Event('input'));
    rowsInput.value = '2';
    rowsInput.dispatchEvent(new Event('input'));
    colsInput.value = '5';
    colsInput.dispatchEvent(new Event('input'));
    minInput.value = '0';
    minInput.dispatchEvent(new Event('input'));
    maxInput.value = '10';
    maxInput.dispatchEvent(new Event('input'));
    marksInput.value = '2, 5, 8';
    marksInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    const buttons = Array.from(host.querySelectorAll('button'));
    buttons.find((b) => b.textContent?.includes('+ Group'))?.click();
    buttons.find((b) => b.textContent?.includes('+ Box'))?.click();
    buttons.find((b) => b.textContent?.includes('+ Note'))?.click();
    buttons.find((b) => b.textContent?.includes('+ Array'))?.click();
    buttons.find((b) => b.textContent?.includes('+ Number Line'))?.click();

    expect(actions).toEqual([
      { type: 'stampGroup', itemCount: 0, label: 'Model' },
      { type: 'stampBox', label: 'Model' },
      { type: 'stampNote', text: '2 + 2 = 4', label: 'Model' },
      { type: 'stampArray', rows: 2, cols: 5, label: 'Model' },
      {
        type: 'stampNumberLine',
        minValue: 0,
        maxValue: 10,
        markedValues: [2, 5, 8],
        label: 'Model',
      },
    ]);
    fixture.destroy();
  });
});
