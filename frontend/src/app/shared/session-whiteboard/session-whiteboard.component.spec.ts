import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { WhiteboardService } from '@core/services/whiteboard.service';
import { SessionWhiteboardComponent } from './session-whiteboard.component';

describe('SessionWhiteboardComponent', () => {
  let httpMock: HttpTestingController;
  let whiteboardService: WhiteboardService;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SessionWhiteboardComponent],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    }).compileComponents();
    httpMock = TestBed.inject(HttpTestingController);
    whiteboardService = TestBed.inject(WhiteboardService);
  });

  afterEach(() => {
    httpMock.verify();
  });

  it('hydrates whiteboard state for runId, emits boardMutated on stamp, and resets on destroy', () => {
    const fixture = TestBed.createComponent(SessionWhiteboardComponent);
    const mutatedSpy = jasmine.createSpy('boardMutated');
    fixture.componentInstance.boardMutated.subscribe(mutatedSpy);
    fixture.componentRef.setInput('runId', 'run-swb-1');
    fixture.componentRef.setInput('students', [
      { id: 'agent-1', name: 'Maya', display_text_color: 'coral' },
    ]);
    fixture.detectChanges();

    const req = httpMock.expectOne((r) => r.url.includes('/api/v1/sessions/run-swb-1/whiteboard'));
    req.flush({
      run_id: 'run-swb-1',
      board_version: 3,
      elements: [],
      freehand_strokes: [],
      narrated_board: 'Ready.',
    });
    fixture.detectChanges();

    expect(whiteboardService.boardVersion()).toBe(3);
    const host = fixture.nativeElement as HTMLElement;
    const groupBtn = Array.from(host.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('+ Group'),
    );
    groupBtn?.click();
    expect(mutatedSpy).toHaveBeenCalledTimes(1);
    expect(whiteboardService.elements().length).toBe(1);

    fixture.destroy();
    expect(whiteboardService.boardVersion()).toBe(0);
    expect(whiteboardService.elements()).toEqual([]);
  });

  it('emits loadFailed when GET /whiteboard errors', () => {
    const fixture = TestBed.createComponent(SessionWhiteboardComponent);
    const failedSpy = jasmine.createSpy('loadFailed');
    fixture.componentInstance.loadFailed.subscribe(failedSpy);
    fixture.componentRef.setInput('runId', 'run-bad');
    fixture.detectChanges();

    const req = httpMock.expectOne((r) => r.url.includes('/api/v1/sessions/run-bad/whiteboard'));
    req.flush({ detail: 'Server offline' }, { status: 503, statusText: 'Service Unavailable' });

    expect(failedSpy).toHaveBeenCalledOnceWith('Server offline');
    fixture.destroy();
  });

  it('cancels an in-flight GET /whiteboard request when runId changes', () => {
    const fixture = TestBed.createComponent(SessionWhiteboardComponent);
    fixture.componentRef.setInput('runId', 'run-first');
    fixture.detectChanges();

    const firstReq = httpMock.expectOne((r) =>
      r.url.includes('/api/v1/sessions/run-first/whiteboard'),
    );

    fixture.componentRef.setInput('runId', 'run-second');
    fixture.detectChanges();

    expect(firstReq.cancelled).toBeTrue();
    const secondReq = httpMock.expectOne((r) =>
      r.url.includes('/api/v1/sessions/run-second/whiteboard'),
    );
    secondReq.flush({
      run_id: 'run-second',
      board_version: 5,
      elements: [],
      freehand_strokes: [],
      narrated_board: 'Second run.',
    });

    expect(whiteboardService.boardVersion()).toBe(5);
    fixture.destroy();
  });
});
