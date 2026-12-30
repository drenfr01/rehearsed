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
});
