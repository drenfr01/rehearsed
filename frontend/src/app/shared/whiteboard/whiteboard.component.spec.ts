import { TestBed } from '@angular/core/testing';
import {
  WhiteboardCommand,
  WhiteboardElement,
  WhiteboardViewState,
} from '@core/models/whiteboard.model';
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

function makeViewState(overrides: Partial<WhiteboardViewState> = {}): WhiteboardViewState {
  return {
    boardVersion: 0,
    narratedBoard: '',
    canUndo: false,
    canRedo: false,
    conflictNotice: '',
    ...overrides,
  };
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
    fixture.componentRef.setInput(
      'viewState',
      makeViewState({ narratedBoard: 'Tank 1 has 3 fish.', boardVersion: 4 }),
    );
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

    const jpegSnap = fixture.componentInstance.captureSnapshot('image/jpeg');
    expect(jpegSnap).not.toBeNull();
    expect(jpegSnap?.mimeType).toBe('image/jpeg');
    expect(jpegSnap?.base64.length).toBeGreaterThan(0);

    // Regression check: student equal-group Konva.Group stays at origin (0,0) so overlays align.
    const studentGroup = getStage(fixture.componentInstance).findOne('#el_s1');
    expect(studentGroup).toBeTruthy();
    expect(studentGroup?.x()).toBe(0);
    expect(studentGroup?.y()).toBe(0);

    fixture.destroy();
  });

  it('renders empty equal groups, boxes, text notes, arrays, and number lines', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    const elements: WhiteboardElement[] = [
      {
        id: 'el_empty',
        kind: 'equal_groups',
        created_by: 'teacher',
        created_at_turn: 1,
        last_modified_by: 'teacher',
        last_modified_at_turn: 1,
        params: { item_count: 0, label: 'Empty Group' },
      },
      {
        id: 'el_box_1',
        kind: 'box',
        created_by: 'student_vex',
        created_at_turn: 1,
        last_modified_by: 'student_vex',
        last_modified_at_turn: 1,
        params: { label: 'Box 1' },
      },
      {
        id: 'el_note_1',
        kind: 'text_note',
        created_by: 'student_vex',
        created_at_turn: 1,
        last_modified_by: 'student_vex',
        last_modified_at_turn: 1,
        params: { text: '3 × 4 = 12', label: 'Rule' },
      },
      {
        id: 'el_arr_1',
        kind: 'array',
        created_by: 'teacher',
        created_at_turn: 1,
        last_modified_by: 'teacher',
        last_modified_at_turn: 1,
        params: { rows: 3, cols: 4, label: 'Grid' },
      },
      {
        id: 'el_nl_1',
        kind: 'number_line',
        created_by: 'student_vex',
        created_at_turn: 1,
        last_modified_by: 'student_vex',
        last_modified_at_turn: 1,
        params: { min_value: 0, max_value: 10, marked_values: [2, 5, 8], label: 'Steps' },
      },
    ];
    fixture.componentRef.setInput('elements', elements);
    fixture.detectChanges();

    const stage = getStage(fixture.componentInstance);
    for (const el of elements) {
      expect(stage.findOne(`#${el.id}`)).toBeTruthy();
    }
    const emptyGroup = stage.findOne('#el_empty') as Konva.Group;
    expect(emptyGroup.find('Circle').length).toBe(0);
    fixture.destroy();
  });

  it('renders agent sketch primitives with all 7 rough.js vector shape kinds inside a card', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    const sketchElement: WhiteboardElement = {
      id: 'el_sketch_1',
      kind: 'sketch',
      created_by: 'student_maya',
      created_at_turn: 1,
      last_modified_by: 'student_maya',
      last_modified_at_turn: 1,
      params: {
        label: '1/3 Bar',
        intent: 'Fraction bar with 3 unequal parts, 1 shaded',
        shapes: [
          { kind: 'rect', x: 10, y: 30, w: 80, h: 30, fill: 'none', dashed: false },
          { kind: 'rect', x: 10, y: 30, w: 18, h: 30, fill: 'hachure', dashed: false },
          { kind: 'ellipse', cx: 80, cy: 20, rx: 5, ry: 8, fill: 'solid' },
          { kind: 'line', x1: 28, y1: 30, x2: 28, y2: 60, dashed: true },
          { kind: 'arrow', x1: 15, y1: 75, x2: 40, y2: 65 },
          {
            kind: 'polyline',
            points: [
              [10, 80],
              [50, 90],
              [90, 80],
            ],
            smooth: true,
            closed: false,
            fill: 'none',
          },
          {
            kind: 'arc',
            cx: 50,
            cy: 50,
            r: 20,
            start_deg: 0,
            end_deg: 90,
            closed_wedge: true,
            fill: 'hachure',
          },
          { kind: 'text', x: 19, y: 74, text: '1/3', size: 'md' },
        ],
      },
    };
    fixture.componentRef.setInput('elements', [sketchElement]);
    fixture.detectChanges();

    const stage = getStage(fixture.componentInstance);
    const sketchGroup = stage.findOne('#el_sketch_1') as Konva.Group;
    expect(sketchGroup).toBeTruthy();
    // Must render as a card (Konva.Image from rough.js), not fall through to linear equation Line
    expect(sketchGroup.find('Image').length).toBeGreaterThanOrEqual(2);
    expect(sketchGroup.find('Line').length).toBe(0);
    fixture.destroy();
  });

  it('renders sketch intent fallback text and ignores degenerate arrow/arc shapes safely', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    const fallbackSketch: WhiteboardElement = {
      id: 'el_sketch_fallback',
      kind: 'sketch',
      created_by: 'student_maya',
      created_at_turn: 1,
      last_modified_by: 'student_maya',
      last_modified_at_turn: 1,
      params: { label: 'Fallback', intent: 'Four tally marks with a diagonal slash' },
    };
    const degenerateSketch: WhiteboardElement = {
      id: 'el_sketch_degenerate',
      kind: 'sketch',
      created_by: 'student_maya',
      created_at_turn: 1,
      last_modified_by: 'student_maya',
      last_modified_at_turn: 1,
      params: {
        label: 'Degenerate',
        shapes: [
          { kind: 'arrow', x1: 50, y1: 50, x2: 50, y2: 50 },
          { kind: 'arc', cx: 50, cy: 50, r: 20, start_deg: 90, end_deg: 90 },
        ],
      },
    };
    fixture.componentRef.setInput('elements', [fallbackSketch, degenerateSketch]);
    fixture.detectChanges();

    const stage = getStage(fixture.componentInstance);
    const fallbackGroup = stage.findOne('#el_sketch_fallback') as Konva.Group;
    const textNodes = fallbackGroup.find('Text') as Konva.Text[];
    expect(textNodes.some((node) => node.text().includes('Four tally marks'))).toBeTrue();
    expect(stage.findOne('#el_sketch_degenerate')).toBeTruthy();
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

    const actions: WhiteboardCommand[] = [];
    fixture.componentInstance.action.subscribe((cmd) => actions.push(cmd));

    const buttons = Array.from(host.querySelectorAll('button'));
    buttons.find((b) => b.textContent?.includes('+ Group'))?.click();
    buttons.find((b) => b.textContent?.includes('+ Line'))?.click();

    expect(actions).toEqual([
      { type: 'stampGroup', itemCount: 50, label: 'Tank A' },
      { type: 'stampLine', slope: -2.5, yIntercept: 4, label: 'Tank A' },
    ]);
    fixture.destroy();
  });

  it('emits simplified freehand stroke on pointer drag and ignores single clicks or disabled state', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.detectChanges();
    const component = fixture.componentInstance;
    const stage = getStage(component);
    const actions: WhiteboardCommand[] = [];
    component.action.subscribe((cmd) => actions.push(cmd));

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

    expect(actions.length).toBe(1);
    const first = actions[0];
    expect(first.type).toBe('addStroke');
    if (first.type === 'addStroke') {
      expect(first.stroke.color).toBe('#0d9488');
      expect(first.stroke.points?.length).toBeGreaterThanOrEqual(4);
    }

    // Single click without drag (< 4 coordinates) is ignored
    ptIndex = 0;
    stage.fire('pointerdown');
    stage.fire('pointerup');
    expect(actions.length).toBe(1);

    // Disabled board blocks drawing
    fixture.componentRef.setInput('disabled', true);
    fixture.detectChanges();
    stage.fire('pointerdown');
    ptIndex = 2;
    stage.fire('pointermove');
    stage.fire('pointerup');
    expect(actions.length).toBe(1);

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

    const actions: WhiteboardCommand[] = [];
    component.action.subscribe((cmd) => actions.push(cmd));

    // Keyboard chip with default 'pen' tool pins the element
    const chip = host.querySelector('[data-testid="board-element-el_s1"]') as HTMLButtonElement;
    chip.click();
    expect(actions).toEqual([{ type: 'pinElement', elementId: 'el_s1' }]);

    // Pin tool via canvas click
    const pinBtn = buttons.find((b) => b.textContent?.includes('Pin'))!;
    pinBtn.click();
    fixture.detectChanges();
    expect(pinBtn.getAttribute('aria-pressed')).toBe('true');
    stage.findOne('#el_t1')?.fire('pointerclick');
    expect(actions).toEqual([
      { type: 'pinElement', elementId: 'el_s1' },
      { type: 'pinElement', elementId: 'el_t1' },
    ]);

    // Label tool ignores blank draft, emits when non-empty
    buttons.find((b) => b.textContent?.includes('Label'))!.click();
    stage.findOne('#el_s1')?.fire('pointerclick');
    expect(actions.length).toBe(2);

    const labelInput = host.querySelector(
      'input[aria-label="Stamp or element label"]',
    ) as HTMLInputElement;
    labelInput.value = 'Tank Renamed';
    labelInput.dispatchEvent(new Event('input'));
    stage.findOne('#el_s1')?.fire('pointerclick');
    expect(actions[2]).toEqual({
      type: 'labelElement',
      elementId: 'el_s1',
      label: 'Tank Renamed',
    });

    // Eraser tool erases element and stroke
    buttons.find((b) => b.textContent?.includes('Erase'))!.click();
    fixture.detectChanges();
    stage.findOne('#el_s1')?.fire('pointerclick');
    stage.findOne('#stroke-1')?.fire('pointerclick');
    expect(actions.slice(3)).toEqual([
      { type: 'eraseElement', elementId: 'el_s1' },
      { type: 'eraseStroke', strokeId: 'stroke-1' },
    ]);

    fixture.destroy();
  });

  it('renders conflict banner, imperfections, and emits undo/redo/clear actions', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.componentRef.setInput(
      'viewState',
      makeViewState({
        conflictNotice: 'Board updated from server.',
        canUndo: true,
        canRedo: true,
      }),
    );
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

  it('scales stage to fit narrow containers below 320px without horizontal clipping', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.detectChanges();

    const host = fixture.nativeElement as HTMLElement;
    const stageHost = host.querySelector('[data-testid="whiteboard-stage"]') as HTMLDivElement;
    stageHost.style.width = '240px';

    const component = fixture.componentInstance as unknown as {
      stage: Konva.Stage;
      fitStageToHost: () => void;
    };
    component.fitStageToHost();

    expect(component.stage.width()).toBe(240);
    expect(component.stage.height()).toBe(160);
    expect(component.stage.scaleX()).toBeCloseTo(240 / 1200, 5);

    fixture.destroy();
  });

  it('shows tool-specific cursor classes, inline hints, and empty-label warning with input focus', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.componentRef.setInput('elements', sampleElements());
    fixture.detectChanges();

    const host = fixture.nativeElement as HTMLElement;
    const stageHost = host.querySelector('[data-testid="whiteboard-stage"]') as HTMLDivElement;
    const buttons = Array.from(host.querySelectorAll('button'));
    const labelInput = host.querySelector(
      'input[aria-label="Stamp or element label"]',
    ) as HTMLInputElement;

    expect(stageHost.classList.contains('tool-pen')).toBeTrue();
    expect(host.querySelector('[data-testid="whiteboard-tool-hint"]')).toBeNull();

    buttons.find((b) => b.textContent?.includes('Pin'))!.click();
    fixture.detectChanges();
    expect(stageHost.classList.contains('tool-pin')).toBeTrue();
    expect(host.querySelector('[data-testid="whiteboard-tool-hint"]')?.textContent).toContain(
      'pin or unpin',
    );

    buttons.find((b) => b.textContent?.includes('Label'))!.click();
    fixture.detectChanges();
    expect(stageHost.classList.contains('tool-label')).toBeTrue();

    // Clicking an element with blank label shows warning and focuses label input
    const focusSpy = spyOn(labelInput, 'focus');
    getStage(fixture.componentInstance).findOne('#el_s1')?.fire('pointerclick');
    fixture.detectChanges();
    expect(focusSpy).toHaveBeenCalledTimes(1);
    expect(host.querySelector('[data-testid="whiteboard-label-warning"]')?.textContent).toContain(
      'Enter label text',
    );

    // Typing a label clears the warning and updates the hint
    labelInput.value = 'Tank A';
    labelInput.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(host.querySelector('[data-testid="whiteboard-label-warning"]')).toBeNull();
    expect(host.querySelector('[data-testid="whiteboard-tool-hint"]')?.textContent).toContain(
      'Tank A',
    );

    buttons.find((b) => b.textContent?.includes('Erase'))!.click();
    fixture.detectChanges();
    expect(stageHost.classList.contains('tool-eraser')).toBeTrue();
    expect(host.querySelector('[data-testid="whiteboard-tool-hint"]')?.textContent).toContain(
      'drag across ink',
    );

    fixture.destroy();
  });

  it('passes ink clicks through outside eraser mode, scales hitStrokeWidth, and drag-erases strokes', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.componentRef.setInput('elements', sampleElements());
    fixture.componentRef.setInput('freehandStrokes', [
      { id: 'stroke-1', color: '#1e293b', width: 3, points: [100, 100, 300, 100] },
    ]);
    fixture.detectChanges();

    const component = fixture.componentInstance;
    const stage = getStage(component);
    const host = fixture.nativeElement as HTMLElement;
    const stageHost = host.querySelector('[data-testid="whiteboard-stage"]') as HTMLDivElement;
    const buttons = Array.from(host.querySelectorAll('button'));

    // In default pen mode, freehand strokes do not listen for clicks
    const strokeBefore = stage.findOne('#stroke-1') as Konva.Line;
    expect(strokeBefore.listening()).toBeFalse();

    // Narrow stage scales hitStrokeWidth up so stroke stays easy to hit (~24 CSS px)
    stageHost.style.width = '480px';
    (component as unknown as { fitStageToHost: () => void }).fitStageToHost();
    buttons.find((b) => b.textContent?.includes('Erase'))!.click();
    fixture.detectChanges();

    const strokeErasing = stage.findOne('#stroke-1') as Konva.Line;
    expect(strokeErasing.listening()).toBeTrue();
    expect(strokeErasing.hitStrokeWidth()).toBeGreaterThanOrEqual(48);

    // Drag across stroke in eraser mode emits eraseStroke once
    const actions: WhiteboardCommand[] = [];
    component.action.subscribe((cmd) => actions.push(cmd));
    const inkLayer = (component as unknown as { inkLayer: Konva.Layer }).inkLayer;
    spyOn(stage, 'getPointerPosition').and.returnValue({ x: 80, y: 40 });
    spyOn(inkLayer, 'getIntersection').and.returnValue(strokeErasing);

    stage.fire('pointerdown');
    stage.fire('pointermove');
    stage.fire('pointermove');
    stage.fire('pointerup');

    expect(actions).toEqual([{ type: 'eraseStroke', strokeId: 'stroke-1' }]);

    fixture.destroy();
  });
});
