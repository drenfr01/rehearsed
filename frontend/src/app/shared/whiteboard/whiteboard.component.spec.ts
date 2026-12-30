import { TestBed } from '@angular/core/testing';
import { WhiteboardComponent } from './whiteboard.component';

describe('WhiteboardComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [WhiteboardComponent],
    }).compileComponents();
  });

  it('renders Konva stage, narrator region, and emits stamp events', () => {
    const fixture = TestBed.createComponent(WhiteboardComponent);
    fixture.componentRef.setInput('narratedBoard', 'Tank 1 has 3 fish.');
    fixture.componentRef.setInput('boardVersion', 4);
    fixture.componentRef.setInput('elements', [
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
    ]);
    fixture.detectChanges();

    const host = fixture.nativeElement as HTMLElement;
    expect(host.querySelector('[data-testid="whiteboard-version"]')?.textContent).toContain('v4');
    expect(host.querySelector('[data-testid="whiteboard-narrator"]')?.textContent).toContain(
      'Tank 1 has 3 fish.',
    );

    const emittedGroups: Array<{ itemCount: number; label: string }> = [];
    fixture.componentInstance.stampGroup.subscribe((evt) => emittedGroups.push(evt));
    const groupBtn = Array.from(host.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('+ Group'),
    );
    groupBtn?.click();
    expect(emittedGroups.length).toBe(1);
    expect(emittedGroups[0].itemCount).toBe(3);

    const snap = fixture.componentInstance.captureSnapshot();
    expect(snap).not.toBeNull();
    expect(snap?.base64.length).toBeGreaterThan(0);

    // Regression check: student equal-group Konva.Group stays at origin (0,0) so overlays align.
    const stage = (
      fixture.componentInstance as unknown as {
        stage: { findOne: (s: string) => { x: () => number; y: () => number } | null } | null;
      }
    ).stage;
    const studentGroup = stage?.findOne('#el_s1');
    expect(studentGroup).toBeTruthy();
    expect(studentGroup?.x()).toBe(0);
    expect(studentGroup?.y()).toBe(0);

    fixture.destroy();
  });
});
