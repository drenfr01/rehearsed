import { TestBed } from '@angular/core/testing';
import { FreehandStroke, WhiteboardElement } from '@core/models/whiteboard.model';
import Konva from 'konva';
import { WhiteboardComponent } from './whiteboard.component';

function sampleElements(): WhiteboardElement[] {
  return [
    {
      id: 'el_s1',
      kind: 'equal_groups',
      created_by: 'student_vex',
      created_at_turn: 1,
      last_modified_by: 'student_vex',
      last_modified_at_turn: 1,
      params: { item_count: 3, label: 'Tank 1' },
    },
    {
      id: 'el_t1',
      kind: 'coordinate_plane',
      created_by: 'teacher',
      created_at_turn: 2,
      last_modified_by: 'teacher',
      last_modified_at_turn: 2,
      params: { slope: 1, y_intercept: 0, label: 'y = x' },
    },
  ];
}

function getStage(component: WhiteboardComponent): Konva.Stage {
  return (component as unknown as { stage: Konva.Stage }).stage;
}

describe('WhiteboardComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [WhiteboardComponent],
    }).compileComponents();
  });

  it('renders Konva stage, narrator region, student Rough group at origin, and captures snapshot', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.componentRef.setInput('narratedBoard', 'Tank 1 has 3 fish.');
    fixture.componentRef.setInput('boardVersion', 4);
    fixture.componentRef.setInput('elements', sampleElements());
    fixture.detectChanges();

    const host = fixture.nativeElement as HTMLElement;
    expect(host.querySelector('[data-testid="whiteboard-version"]')?.textContent).toContain('v4');
    expect(host.querySelector('[data-testid="whiteboard-narrator"]')?.textContent).toContain(
      'Tank 1 has 3 fish.',
    );

    const snap = fixture.componentInstance.captureSnapshot();
    expect(snap).not.toBeNull();
    expect(snap?.base64.length).toBeGreaterThan(0);

    // Regression check: student equal-group Konva.Group stays at origin (0,0) so overlays align.
    const studentGroup = getStage(fixture.componentInstance).findOne('#el_s1');
    expect(studentGroup).toBeTruthy();
    expect(studentGroup?.x()).toBe(0);
    expect(studentGroup?.y()).toBe(0);

    fixture.destroy();
  });

  it('stamps equal groups and linear equations with clamped inputs and trimmed labels', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.detectChanges();
    const host = fixture.nativeElement as HTMLElement;

    const labelInput = host.querySelector(
      'input[aria-label="Stamp or element label"]',
    ) as HTMLInputElement;
    const countInput = host.querySelector(
      'input[aria-label="Equal group item count"]',
    ) as HTMLInputElement;
    const slopeInput = host.querySelector('input[aria-label="Line slope"]') as HTMLInputElement;
    const interceptInput = host.querySelector(
      'input[aria-label="Line y-intercept"]',
    ) as HTMLInputElement;

    labelInput.value = '  Tank A  ';
    labelInput.dispatchEvent(new Event('input'));
    countInput.value = '999';
    countInput.dispatchEvent(new Event('input'));
    slopeInput.value = '-2.5';
    slopeInput.dispatchEvent(new Event('input'));
    interceptInput.value = '4';
    interceptInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    const groups: Array<{ itemCount: number; label: string }> = [];
    const lines: Array<{ slope: number; yIntercept: number; label: string }> = [];
    fixture.componentInstance.stampGroup.subscribe((evt) => groups.push(evt));
    fixture.componentInstance.stampLine.subscribe((evt) => lines.push(evt));

    const buttons = Array.from(host.querySelectorAll('button'));
    buttons.find((b) => b.textContent?.includes('+ Group'))?.click();
    buttons.find((b) => b.textContent?.includes('+ Line'))?.click();

    expect(groups).toEqual([{ itemCount: 50, label: 'Tank A' }]);
    expect(lines).toEqual([{ slope: -2.5, yIntercept: 4, label: 'Tank A' }]);
    fixture.destroy();
  });

  it('emits simplified freehand stroke on pointer drag and ignores single clicks or disabled state', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.detectChanges();
    const component = fixture.componentInstance;
    const stage = getStage(component);
    const strokes: FreehandStroke[] = [];
    component.strokeAdded.subscribe((s) => strokes.push(s));

    // Switch color swatch -> selects pen tool and updates color
    const host = fixture.nativeElement as HTMLElement;
    const tealSwatch = host.querySelector(
      'button[aria-label="Select Teal pen color"]',
    ) as HTMLButtonElement;
    tealSwatch.click();
    fixture.detectChanges();
    expect(tealSwatch.getAttribute('aria-pressed')).toBe('true');

    // Drag across 3 points -> emits simplified stroke
    const points = [
      { x: 10, y: 10 },
      { x: 50, y: 10 },
      { x: 100, y: 60 },
    ];
    let ptIndex = 0;
    spyOn(stage, 'getPointerPosition').and.callFake(() => points[ptIndex]);

    stage.fire('pointerdown');
    ptIndex = 1;
    stage.fire('pointermove');
    ptIndex = 2;
    stage.fire('pointermove');
    stage.fire('pointerup');

    expect(strokes.length).toBe(1);
    expect(strokes[0].color).toBe('#0d9488');
    expect(strokes[0].points?.length).toBeGreaterThanOrEqual(4);

    // Single click without drag (< 4 coordinates) is ignored
    ptIndex = 0;
    stage.fire('pointerdown');
    stage.fire('pointerup');
    expect(strokes.length).toBe(1);

    // Disabled board blocks drawing
    fixture.componentRef.setInput('disabled', true);
    fixture.detectChanges();
    stage.fire('pointerdown');
    ptIndex = 2;
    stage.fire('pointermove');
    stage.fire('pointerup');
    expect(strokes.length).toBe(1);

    fixture.destroy();
  });

  it('supports pin, label, and eraser tools on elements and ink strokes, plus keyboard chips', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.componentRef.setInput('elements', sampleElements());
    fixture.componentRef.setInput('freehandStrokes', [
      { id: 'stroke-1', color: '#1e293b', width: 3, points: [0, 0, 50, 50] },
    ]);
    fixture.detectChanges();

    const component = fixture.componentInstance;
    const stage = getStage(component);
    const host = fixture.nativeElement as HTMLElement;
    const buttons = Array.from(host.querySelectorAll('button'));

    const pinned: Array<string | null> = [];
    const labeled: Array<{ elementId: string; label: string }> = [];
    const erasedElements: string[] = [];
    const erasedStrokes: string[] = [];
    component.elementPinned.subscribe((id) => pinned.push(id));
    component.elementLabeled.subscribe((evt) => labeled.push(evt));
    component.elementErased.subscribe((id) => erasedElements.push(id));
    component.strokeErased.subscribe((id) => erasedStrokes.push(id));

    // Keyboard chip with default 'pen' tool pins the element
    const chip = host.querySelector('[data-testid="board-element-el_s1"]') as HTMLButtonElement;
    chip.click();
    expect(pinned).toEqual(['el_s1']);

    // Pin tool via canvas click
    const pinBtn = buttons.find((b) => b.textContent?.includes('Pin'))!;
    pinBtn.click();
    fixture.detectChanges();
    expect(pinBtn.getAttribute('aria-pressed')).toBe('true');
    stage.findOne('#el_t1')?.fire('pointerclick');
    expect(pinned).toEqual(['el_s1', 'el_t1']);

    // Label tool ignores blank draft, emits when non-empty
    buttons.find((b) => b.textContent?.includes('Label'))!.click();
    stage.findOne('#el_s1')?.fire('pointerclick');
    expect(labeled).toEqual([]);

    const labelInput = host.querySelector(
      'input[aria-label="Stamp or element label"]',
    ) as HTMLInputElement;
    labelInput.value = 'Tank Renamed';
    labelInput.dispatchEvent(new Event('input'));
    stage.findOne('#el_s1')?.fire('pointerclick');
    expect(labeled).toEqual([{ elementId: 'el_s1', label: 'Tank Renamed' }]);

    // Eraser tool erases element and stroke
    buttons.find((b) => b.textContent?.includes('Erase'))!.click();
    stage.findOne('#el_s1')?.fire('pointerclick');
    stage.findOne('#stroke-1')?.fire('pointerclick');
    expect(erasedElements).toEqual(['el_s1']);
    expect(erasedStrokes).toEqual(['stroke-1']);

    fixture.destroy();
  });

  it('renders conflict banner, imperfections, and emits undo/redo/clear actions', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.componentRef.setInput('conflictNotice', 'Board updated from server.');
    fixture.componentRef.setInput('canUndo', true);
    fixture.componentRef.setInput('canRedo', true);
    fixture.componentRef.setInput('focusedElementId', 'el_imp');
    fixture.componentRef.setInput('elements', [
      {
        id: 'el_imp',
        kind: 'equal_groups',
        created_by: 'student_vex',
        created_at_turn: 1,
        last_modified_by: 'student_vex',
        last_modified_at_turn: 1,
        params: { item_count: 4, label: 'Hidden Label', highlighted: true },
        imperfections: ['missing_labels', 'unequal_spacing', 'crossed_out'],
      },
    ]);
    fixture.detectChanges();

    const host = fixture.nativeElement as HTMLElement;
    expect(host.querySelector('.conflict-banner')?.textContent).toContain(
      'Board updated from server.',
    );

    const undoSpy = jasmine.createSpy('undo');
    const redoSpy = jasmine.createSpy('redo');
    const clearSpy = jasmine.createSpy('clear');
    fixture.componentInstance.undoRequested.subscribe(undoSpy);
    fixture.componentInstance.redoRequested.subscribe(redoSpy);
    fixture.componentInstance.boardCleared.subscribe(clearSpy);

    (
      host.querySelector('button[aria-label="Undo whiteboard action"]') as HTMLButtonElement
    ).click();
    (
      host.querySelector('button[aria-label="Redo whiteboard action"]') as HTMLButtonElement
    ).click();
    (host.querySelector('button[aria-label="Clear whiteboard"]') as HTMLButtonElement).click();

    expect(undoSpy).toHaveBeenCalledTimes(1);
    expect(redoSpy).toHaveBeenCalledTimes(1);
    expect(clearSpy).toHaveBeenCalledTimes(1);

    fixture.destroy();
  });
});
