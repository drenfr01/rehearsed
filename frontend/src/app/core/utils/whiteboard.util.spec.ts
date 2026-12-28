import {
  MAX_FREEHAND_STROKES,
  MAX_POINTS_PER_STROKE,
  capFreehandStrokes,
  computeEqualGroupBox,
  computeGroupItemCenters,
  computeLinearEquationSegment,
  isStudentElement,
  isWhiteboardConflictDetail,
  resolveElementStrokeColor,
  simplifyPolylineRdp,
} from './whiteboard.util';

describe('whiteboard.util', () => {
  it('simplifies collinear points with Ramer-Douglas-Peucker', () => {
    const line = [0, 0, 10, 0, 20, 0, 30, 0, 40, 0];
    expect(simplifyPolylineRdp(line, 1)).toEqual([0, 0, 40, 0]);
  });

  it('caps freehand stroke count and point length as even coordinate pairs', () => {
    const strokes = Array.from({ length: MAX_FREEHAND_STROKES + 5 }, (_, idx) => ({
      id: `s-${idx}`,
      color: '#111',
      width: 40,
      points: Array.from({ length: MAX_POINTS_PER_STROKE + 41 }, (__, j) =>
        j % 2 === 0 ? j : Math.sin(j) * 50,
      ),
    }));
    const capped = capFreehandStrokes(strokes);
    expect(capped.length).toBe(MAX_FREEHAND_STROKES);
    expect(capped[0].width).toBe(24);
    expect(capped[0].points.length).toBeLessThanOrEqual(MAX_POINTS_PER_STROKE);
    expect(capped[0].points.length % 2).toBe(0);
  });

  it('distinguishes student elements and maps display colors', () => {
    const teacherEl = {
      id: 't1',
      kind: 'equal_groups' as const,
      created_by: 'teacher',
      created_at_turn: 0,
      last_modified_by: 'teacher',
      last_modified_at_turn: 0,
      params: { item_count: 2 },
    };
    const studentEl = { ...teacherEl, id: 's1', created_by: 'student_vex' };

    expect(isStudentElement(teacherEl)).toBeFalse();
    expect(isStudentElement(studentEl)).toBeTrue();
    expect(resolveElementStrokeColor(teacherEl, new Map())).toBe('#1e293b');
    expect(resolveElementStrokeColor(studentEl, new Map([['student_vex', 'coral']]))).toBe(
      '#e11d48',
    );
  });

  it('computes deterministic layouts for equal groups and linear equations', () => {
    const box = computeEqualGroupBox(0);
    const items = computeGroupItemCenters(box, 6, false);
    const jittered = computeGroupItemCenters(box, 6, true);
    expect(items.length).toBe(6);
    expect(jittered.length).toBe(6);
    expect(jittered[0].x).not.toBe(items[0].x);

    const seg = computeLinearEquationSegment(1, 0);
    expect(seg).not.toBeNull();
    expect(seg!.length).toBe(4);
    expect(computeLinearEquationSegment(Number.NaN, 0)).toBeNull();
  });

  it('validates WhiteboardConflictDetail type guard', () => {
    expect(
      isWhiteboardConflictDetail({
        message: 'Conflict',
        board_version: 3,
        elements: [],
        freehand_strokes: [],
      }),
    ).toBeTrue();
    expect(isWhiteboardConflictDetail({ message: 'Conflict' })).toBeFalse();
  });
});
