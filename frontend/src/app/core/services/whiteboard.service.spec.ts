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

  it('hydrates state from GET /whiteboard', async () => {
    const promise = firstValueFrom(service.loadState('run-wb-1'));
    const req = httpMock.expectOne((r) => r.url.includes('/api/v1/sessions/run-wb-1/whiteboard'));
    expect(req.request.method).toBe('GET');
    req.flush({
      run_id: 'run-wb-1',
      board_version: 2,
      elements: [
        {
          id: 'el_1',
          kind: 'equal_groups',
          created_by: 'student_vex',
          created_at_turn: 1,
          last_modified_by: 'student_vex',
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
  });

  it('supports stamp, pin, erase, clear, undo, redo, and buildTurnPayload', () => {
    service.stampEqualGroup(3, 'Tank 1');
    expect(service.elements().length).toBe(1);
    expect(service.pendingTeacherOps()[0].action).toBe('add_group');

    const stampedId = service.elements()[0].id;
    service.pinElement(stampedId);
    expect(service.focusedElementId()).toBe(stampedId);
    service.pinElement(stampedId);
    expect(service.focusedElementId()).toBeNull();
    service.pinElement(stampedId);

    const payload = service.buildTurnPayload(() => ({ base64: 'YWJj', mimeType: 'image/webp' }));
    expect(payload.board_diff.length).toBe(1);
    expect(payload.focused_element_id).toBe(stampedId);
    expect(payload.snapshot_base64).toBe('YWJj');

    service.undo();
    expect(service.elements().length).toBe(0);
    service.redo();
    expect(service.elements().length).toBe(1);

    service.eraseElement(stampedId);
    expect(service.elements().length).toBe(0);

    service.clearBoard();
    expect(service.pendingTeacherOps()).toEqual([{ action: 'clear_board' }]);
  });

  it('preserves unsaved local freehand strokes on 409 conflict reconciliation', () => {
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
});
