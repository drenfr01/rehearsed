import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { firstValueFrom } from 'rxjs';
import { WhiteboardService } from './whiteboard.service';

describe('WhiteboardService', () => {
  let service: WhiteboardService;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(WhiteboardService);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify();
  });

  it('hydrates state from GET /whiteboard and generates unique IDs after reload', async () => {
    const promise = firstValueFrom(service.loadState('run-wb-1'));
    const req = httpMock.expectOne((r) => r.url.includes('/api/v1/sessions/run-wb-1/whiteboard'));
    expect(req.request.method).toBe('GET');
    req.flush({
      run_id: 'run-wb-1',
      board_version: 2,
      elements: [
        {
          id: 'el_t_group_1',
          kind: 'equal_groups',
          created_by: 'teacher',
          created_at_turn: 1,
          last_modified_by: 'teacher',
          last_modified_at_turn: 1,
          params: { item_count: 3, label: 'Tank 1' },
        },
      ],
      freehand_strokes: [{ id: 'st-1', color: '#111', width: 3, points: [0, 0, 10, 10] }],
      narrated_board: 'Board contains 1 element(s).',
    });

    await promise;
    expect(service.boardVersion()).toBe(2);
    expect(service.elements().length).toBe(1);
    expect(service.freehandStrokes().length).toBe(1);
    expect(service.narratedBoard()).toContain('1 element');

    service.stampEqualGroup(4, '');
    const ids = service.elements().map((el) => el.id);
    expect(new Set(ids).size).toBe(2);
    expect(service.elements()[1].params?.label).toBe('Group 2');
  });

  it('supports stamp group/line, label, pin, erase, clear, undo/redo with focus, and buildTurnPayload', () => {
    service.stampEqualGroup(3, 'Tank 1');
    service.stampLinearEquation(2, -1, '');
    expect(service.elements().length).toBe(2);
    expect(service.elements()[1].params?.label).toBe('y = 2x + -1');

    const groupId = service.elements()[0].id;
    service.labelElement(groupId, '   '); // blank no-op
    expect(service.elements()[0].params?.label).toBe('Tank 1');
    service.labelElement(groupId, 'Tank Renamed');
    expect(service.elements()[0].params?.label).toBe('Tank Renamed');

    service.pinElement(groupId);
    expect(service.focusedElementId()).toBe(groupId);
    service.pinElement(groupId);
    expect(service.focusedElementId()).toBeNull();
    service.pinElement(groupId);

    const payload = service.buildTurnPayload(() => ({ base64: 'YWJj', mimeType: 'image/webp' }));
    expect(payload.board_diff.length).toBe(3);
    expect(payload.focused_element_id).toBe(groupId);
    expect(payload.snapshot_base64).toBe('YWJj');

    // Erasing a pinned element clears focus; undo restores both element and focus
    service.eraseElement(groupId);
    expect(service.elements().length).toBe(1);
    expect(service.focusedElementId()).toBeNull();
    service.undo();
    expect(service.elements().length).toBe(2);
    expect(service.focusedElementId()).toBe(groupId);
    service.redo();
    expect(service.elements().length).toBe(1);

    service.addFreehandStroke({ id: 'st-local', color: '#000', width: 3, points: [0, 0, 10, 10] });
    service.eraseStroke('st-local');
    expect(service.freehandStrokes()).toEqual([]);

    service.clearBoard();
    expect(service.pendingTeacherOps()).toEqual([{ action: 'clear_board' }]);
  });

  it('reconciles 409 conflicts and Tx-2 conflict flags while preserving unsaved local strokes', () => {
    service.addFreehandStroke({ id: 'local-1', color: '#000', width: 3, points: [0, 0, 20, 20] });
    service.reconcileConflict({
      message: 'Conflict',
      board_version: 5,
      elements: [],
      freehand_strokes: [{ id: 'server-1', color: '#0d9488', width: 3, points: [1, 1, 5, 5] }],
    });

    expect(service.boardVersion()).toBe(5);
    expect(service.freehandStrokes().map((s) => s.id)).toEqual(['server-1', 'local-1']);
    expect(service.conflictNotice()).toContain('unsent marks were kept');

    // Defensive guard if applyServerUpdate receives conflict: true
    service.applyServerUpdate({
      turn_id: 't-conflict',
      board_version: 6,
      elements: [],
      freehand_strokes: [{ id: 'server-1', color: '#0d9488', width: 3, points: [1, 1, 5, 5] }],
      narrated_board: 'Updated',
      student_actions: [],
      fallback_triggered: false,
      conflict: true,
    });
    expect(service.boardVersion()).toBe(6);
    expect(service.freehandStrokes().map((s) => s.id)).toEqual(['server-1', 'local-1']);

    // Normal server update clears conflict notice and undo history
    service.applyServerUpdate({
      turn_id: 't-ok',
      board_version: 7,
      elements: [],
      freehand_strokes: [],
      narrated_board: 'Clean',
      student_actions: [],
      fallback_triggered: false,
    });
    expect(service.boardVersion()).toBe(7);
    expect(service.conflictNotice()).toBe('');
    expect(service.canUndo()).toBeFalse();

    service.syncBoardVersion(9);
    expect(service.boardVersion()).toBe(9);
    service.syncBoardVersion(-1);
    expect(service.boardVersion()).toBe(9);

    service.reset();
    expect(service.boardVersion()).toBe(0);
    expect(service.narratedBoard()).toBe('');
  });

  it('caps undo stack at 30 snapshots', () => {
    for (let i = 0; i < 35; i++) {
      service.stampEqualGroup(2, `G${i}`);
    }
    let undos = 0;
    while (service.canUndo()) {
      service.undo();
      undos++;
    }
    expect(undos).toBe(30);
  });

  it('downloads research export blob from /export?format=zip', async () => {
    const promise = firstValueFrom(service.downloadResearchExport('run-wb-1', 'zip'));
    const req = httpMock.expectOne(
      (r) => r.url.includes('/api/v1/sessions/run-wb-1/export') && r.url.includes('format=zip'),
    );
    expect(req.request.responseType).toBe('blob');
    req.flush(new Blob(['zipdata'], { type: 'application/zip' }));
    const blob = await promise;
    expect(blob.size).toBe(7);
  });

  it('dispatches discriminated WhiteboardCommand actions and exposes combined viewState', () => {
    service.dispatch({ type: 'stampGroup', itemCount: 4, label: 'Dispatched Group' });
    const id = service.elements()[0].id;
    service.dispatch({ type: 'labelElement', elementId: id, label: 'Renamed' });
    service.dispatch({ type: 'pinElement', elementId: id });
    service.dispatch({
      type: 'addStroke',
      stroke: { id: 'st-d1', color: '#111', width: 3, points: [0, 0, 10, 10] },
    });

    expect(service.viewState()).toEqual({
      boardVersion: 0,
      narratedBoard: '',
      canUndo: true,
      canRedo: false,
      conflictNotice: '',
    });
    expect(service.elements()[0].params?.label).toBe('Renamed');
    expect(service.focusedElementId()).toBe(id);

    service.dispatch({ type: 'eraseStroke', strokeId: 'st-d1' });
    expect(service.freehandStrokes()).toEqual([]);

    service.dispatch({ type: 'undo' });
    expect(service.viewState().canRedo).toBeTrue();
    service.dispatch({ type: 'redo' });

    service.dispatch({ type: 'eraseElement', elementId: id });
    expect(service.elements()).toEqual([]);

    service.dispatch({ type: 'stampLine', slope: 2, yIntercept: 1, label: 'L1' });
    expect(service.elements().length).toBe(1);

    service.dispatch({ type: 'clearBoard' });
    expect(service.elements()).toEqual([]);
  });

  it('clears missing_labels imperfection when labeling a student element while keeping other flags', () => {
    service.applyServerUpdate({
      turn_id: 't1',
      board_version: 1,
      elements: [
        {
          id: 'el_s1',
          kind: 'equal_groups',
          created_by: 'student_vex',
          created_at_turn: 1,
          last_modified_by: 'student_vex',
          last_modified_at_turn: 1,
          params: { item_count: 3 },
          imperfections: ['missing_labels', 'unequal_spacing'],
        },
      ],
      freehand_strokes: [],
      narrated_board: 'Tank',
      student_actions: [],
      fallback_triggered: false,
    });

    service.labelElement('el_s1', 'Tank 1');
    expect(service.elements()[0].params?.label).toBe('Tank 1');
    expect(service.elements()[0].imperfections).toEqual(['unequal_spacing']);
  });

  it('stamps empty groups, boxes, text notes, arrays, and number lines via dispatch', () => {
    service.dispatch({ type: 'stampGroup', itemCount: 0, label: 'Empty' });
    service.dispatch({ type: 'stampBox', label: 'Blank Box' });
    service.dispatch({ type: 'stampNote', text: '3 × 4 = 12', label: 'Equation' });
    service.dispatch({ type: 'stampArray', rows: 3, cols: 4, label: 'Grid' });
    service.dispatch({
      type: 'stampNumberLine',
      minValue: 0,
      maxValue: 10,
      markedValues: [2.5, 5],
      label: 'Line',
    });

    expect(service.elements().map((el) => el.kind)).toEqual([
      'equal_groups',
      'box',
      'text_note',
      'array',
      'number_line',
    ]);
    expect(service.elements()[0].params?.item_count).toBe(0);
    expect(service.elements()[2].params?.text).toBe('3 × 4 = 12');
    expect(service.elements()[3].params?.rows).toBe(3);
    expect(service.elements()[3].params?.cols).toBe(4);
    expect(service.elements()[4].params?.marked_values).toEqual([2.5, 5]);
    expect(service.pendingTeacherOps().map((op) => op.action)).toEqual([
      'add_group',
      'add_box',
      'add_text_note',
      'add_array',
      'add_number_line',
    ]);

    // Invalid ranges or blank notes are ignored without mutating board state
    service.dispatch({ type: 'stampNote', text: '   ', label: '' });
    service.dispatch({
      type: 'stampNumberLine',
      minValue: 10,
      maxValue: 5,
      markedValues: [],
      label: '',
    });
    expect(service.elements().length).toBe(5);
  });
});
