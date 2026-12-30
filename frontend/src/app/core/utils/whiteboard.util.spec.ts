import {
  MAX_FREEHAND_STROKES,
  MAX_POINTS_PER_STROKE,
  capFreehandStrokes,
  computeArrayGridCells,
  computeEqualGroupBox,
  computeGroupItemCenters,
  computeLinearEquationSegment,
  computeNumberLineLayout,
  generateLocalElementId,
  isStudentElement,
  isWhiteboardConflictDetail,
  parseMarkedValues,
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
    expect(capped[0].points!.length).toBeLessThanOrEqual(MAX_POINTS_PER_STROKE);
    expect(capped[0].points!.length % 2).toBe(0);
  });

  it('distinguishes student elements and maps display colors from shared palette', () => {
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

  it('computes deterministic layouts and deduplicates viewport corner intersections', () => {
    const box = computeEqualGroupBox(0);
    expect(computeGroupItemCenters(box, 0, false)).toEqual([]);
    const items = computeGroupItemCenters(box, 6, false);
    const jittered = computeGroupItemCenters(box, 6, true);
    expect(items.length).toBe(6);
    expect(jittered.length).toBe(6);
    expect(jittered[0].x).not.toBe(items[0].x);

    const seg = computeLinearEquationSegment(1, 0);
    expect(seg).not.toBeNull();
    expect(seg!.length).toBe(4);

    // Passes through both (-10, -7) and (10, 7) corners -> still returns distinct endpoints
    const diagCorner = computeLinearEquationSegment(0.7, 0);
    expect(diagCorner).not.toBeNull();
    expect(
      Math.hypot(diagCorner![2] - diagCorner![0], diagCorner![3] - diagCorner![1]),
    ).toBeGreaterThan(500);

    // Touches only a single corner (-10, 7) -> no visible segment
    expect(computeLinearEquationSegment(1, 17)).toBeNull();
    expect(computeLinearEquationSegment(Number.NaN, 0)).toBeNull();
  });

  it('generates distinct local element IDs across calls', () => {
    const a = generateLocalElementId('group');
    const b = generateLocalElementId('group');
    const c = generateLocalElementId('line');
    expect(a).toMatch(/^el_t_group_/);
    expect(c).toMatch(/^el_t_line_/);
    expect(generateLocalElementId('box')).toMatch(/^el_t_box_/);
    expect(generateLocalElementId('note')).toMatch(/^el_t_note_/);
    expect(generateLocalElementId('array')).toMatch(/^el_t_array_/);
    expect(generateLocalElementId('nline')).toMatch(/^el_t_nline_/);
    expect(a).not.toBe(b);
  });

  it('computes array grid cells, number line layout, and parses marked values safely', () => {
    const box = computeEqualGroupBox(0);
    const cells = computeArrayGridCells(box, 3, 4);
    expect(cells.length).toBe(12);
    expect(cells[0].width).toBeGreaterThan(0);
    expect(cells[0].height).toBeGreaterThan(0);

    const layout = computeNumberLineLayout(0, 10, [2, 5, 99]);
    expect(layout).not.toBeNull();
    expect(layout!.ticks.length).toBeGreaterThanOrEqual(2);
    expect(layout!.marks.map((m) => m.value)).toEqual([2, 5]);
    expect(computeNumberLineLayout(10, 0, [])).toBeNull();

    expect(parseMarkedValues('1, 2.5, bad, 7, , -3')).toEqual([1, 2.5, 7, -3]);
    expect(parseMarkedValues('1,2,3,4,5,6,7,8,9,10,11,12,13,14').length).toBe(12);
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
