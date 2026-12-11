// WP-3D parametric curve: the four zone sliders only derive
// `curves.luma.points`; these tests pin the generator's invariants so the
// host/shader stay on the one existing curve path.
import { describe, expect, it } from 'vitest';
import {
  ADJUSTMENTS_DEFAULT,
  CURVE_IDENTITY,
  CURVE_TABLE_SIZE,
  CURVES_IDENTITY,
  PARAMETRIC_RANGE,
  PARAMETRIC_SHIFT,
  PARAMETRIC_SPLITS,
  type CurveSet,
  type ParametricCurves,
  clearParametric,
  curveIsIdentity,
  decodeAdjustments,
  decodeParametric,
  parametricIsNeutral,
  parametricLumaPoints,
  parametricNeutral,
  syncParametric,
  syncParametricCurves,
  wireAdjustments,
  withParametricLuma,
} from './adjustments';
import { decodeSidecar, encodeSidecar, newSidecar } from './sidecar';

const SLIDERS = ['highlights', 'lights', 'darks', 'shadows'] as const;

/** The task's 16 cases: each slider alone at ±50 and ±100. */
const SINGLE_SLIDER_CASES: ParametricCurves[] = SLIDERS.flatMap((key) =>
  [50, -50, 100, -100].map((value) => ({ ...parametricNeutral(), [key]: value })),
);

/** The 16 corners of the `-100…100` slider box. */
const VERTEX_CASES: ParametricCurves[] = Array.from({ length: 16 }, (_, mask) => {
  const p = parametricNeutral();
  SLIDERS.forEach((key, i) => {
    p[key] = (mask & (1 << i)) === 0 ? -PARAMETRIC_RANGE : PARAMETRIC_RANGE;
  });
  return p;
});

const ALL_CASES = [...SINGLE_SLIDER_CASES, ...VERTEX_CASES];

describe('parametric luma curve', () => {
  it('(a) all zero returns the exact legacy two-point identity curve', () => {
    const points = parametricLumaPoints(parametricNeutral());

    // Point for point the curve the editor shipped before the sliders existed.
    expect(points).toEqual(CURVE_IDENTITY.points);
    expect(points).toEqual(CURVES_IDENTITY.luma.points);
    expect(curveIsIdentity({ points })).toBe(true);
    // Two points, not 256: the host's `curvesActive` test then takes its
    // bit-exact bypass instead of sampling a 256-entry identity table.
    expect(points).toHaveLength(2);
    // A copy, so a caller cannot corrupt the shared identity constant.
    expect(points).not.toBe(CURVE_IDENTITY.points);
    expect(points[0]).not.toBe(CURVE_IDENTITY.points[0]);

    // An old document has no `parametric` key: zeros, and its points stay.
    const legacy = decodeAdjustments({ curves: { luma: { points: [[0, 0], [0.4, 0.7], [1, 1]] } } });
    expect(legacy.curves.parametric).toEqual(parametricNeutral());
    expect(legacy.curves.luma.points).toEqual([[0, 0], [0.4, 0.7], [1, 1]]);
    expect(parametricIsNeutral(undefined)).toBe(true);
  });

  it('(b) keeps all 16 single-slider cases non-decreasing across 256 points', () => {
    expect(SINGLE_SLIDER_CASES).toHaveLength(16);
    let checked = 0;
    const violations: string[] = [];
    for (const p of SINGLE_SLIDER_CASES) {
      const points = parametricLumaPoints(p);
      expect(points).toHaveLength(CURVE_TABLE_SIZE);
      for (let i = 0; i < points.length; i++) {
        const [x, y] = points[i]!;
        expect(x).toBeGreaterThanOrEqual(0);
        expect(x).toBeLessThanOrEqual(1);
        expect(y).toBeGreaterThanOrEqual(0);
        expect(y).toBeLessThanOrEqual(1);
        if (i === 0) continue;
        const dy = y - points[i - 1]![1];
        checked++;
        if (dy < 0) violations.push(`${JSON.stringify(p)} i=${i} dy=${dy}`);
        // x must stay strictly ascending for `validatePoints` (agent writes).
        expect(x).toBeGreaterThan(points[i - 1]![0]);
      }
    }
    expect(violations).toEqual([]);
    expect(checked).toBe(16 * (CURVE_TABLE_SIZE - 1)); // 4080 differences
  });

  it('(b+) covers every combination: monotone at all 16 +/-100 corners, whose anchors are linear in the sliders', () => {
    // The five control-point displacements are a linear function of the four
    // amounts; a linear inequality over the box attains its minimum at a
    // corner, so "monotone at all 16 corners" extends to every -100..100 mix.
    expect(VERTEX_CASES).toHaveLength(16);
    let checked = 0;
    const violations: string[] = [];
    for (const p of VERTEX_CASES) {
      const points = parametricLumaPoints(p);
      expect(points).toHaveLength(CURVE_TABLE_SIZE);
      for (let i = 1; i < points.length; i++) {
        const dy = points[i]![1] - points[i - 1]![1];
        checked++;
        if (dy < 0) violations.push(`${JSON.stringify(p)} i=${i} dy=${dy}`);
      }
    }
    expect(violations).toEqual([]);
    expect(checked).toBe(16 * (CURVE_TABLE_SIZE - 1));

    let worst = 0;
    for (const p of ALL_CASES) {
      for (const [x, y] of parametricLumaPoints(p)) worst = Math.max(worst, Math.abs(y - x));
    }
    // Within the per-zone formula's maximum displacement of 0.25 (floating
    // point: the band edge can round by one ulp).
    expect(worst).toBeLessThanOrEqual(PARAMETRIC_SHIFT + 1e-12);
  });

  it('(c) pins the ends to exactly (0,0) and (1,1)', () => {
    for (const p of ALL_CASES) {
      const points = parametricLumaPoints(p);
      const first = points[0]!;
      const last = points.at(-1)!;
      expect(first).toEqual([0, 0]);
      expect(last).toEqual([1, 1]);
      expect(Object.is(first[1], 0)).toBe(true);
      expect(Object.is(last[1], 1)).toBe(true);
    }
    // The partition itself is the fixed wire contract the panel draws.
    expect(PARAMETRIC_SPLITS).toEqual([0, 0.25, 0.5, 0.75, 1]);
  });

  it('(d) is deterministic bit for bit and does not mutate its input', () => {
    for (const p of ALL_CASES) {
      const before = structuredClone(p);
      const a = parametricLumaPoints(p);
      const b = parametricLumaPoints(p);
      expect(p).toEqual(before);
      expect(a).toEqual(b);
      expect(a.flat()).toEqual(b.flat());
      expect(JSON.stringify(a)).toBe(JSON.stringify(b));
    }
  });

  it('(e) round-trips the four values on the wire, clamps out of range and defaults to zero', () => {
    const record: ParametricCurves = { highlights: 60, lights: -20, darks: 35, shadows: -100 };
    const wired = wireAdjustments(withParametricLuma(ADJUSTMENTS_DEFAULT, record));
    const wiredCurves = (wired as { curves: CurveSet }).curves;
    expect(wiredCurves.parametric).toEqual(record);
    expect(wiredCurves.luma.points).toEqual(parametricLumaPoints(record));

    const back = decodeAdjustments(wired);
    expect(back.curves.parametric).toEqual(record);
    expect(back.curves.luma.points).toEqual(parametricLumaPoints(record));
    // Same input twice through the wire: still exactly deterministic.
    expect(decodeAdjustments(wired).curves.luma.points).toEqual(parametricLumaPoints(record));

    expect(decodeParametric({ highlights: 150, lights: -150, darks: Infinity, shadows: '9' })).toEqual({
      highlights: PARAMETRIC_RANGE,
      lights: -PARAMETRIC_RANGE,
      darks: 0,
      shadows: 0,
    });
    expect(decodeParametric(undefined)).toEqual(parametricNeutral());
    expect(decodeParametric(null)).toEqual(parametricNeutral());
    expect(decodeAdjustments({}).curves.parametric).toEqual(parametricNeutral());
    expect(decodeAdjustments({ curves: 'red' }).curves.parametric).toEqual(parametricNeutral());

    // The close/reopen path (sidecar encode -> decode) keeps both the slider
    // record and the derived shape, so the panel reopens where it was.
    const sidecar = newSidecar();
    sidecar.adjustments = withParametricLuma(sidecar.adjustments, record);
    const reopened = decodeSidecar(encodeSidecar(sidecar));
    expect(reopened.adjustments.curves.parametric).toEqual(record);
    expect(reopened.adjustments.curves.luma.points).toEqual(parametricLumaPoints(record));
    // A document written before WP-3D has no key: zeros, points untouched.
    const legacyRaw = encodeSidecar(sidecar);
    const legacyCurves = (legacyRaw.adjustments as { curves: Record<string, unknown> }).curves;
    legacyCurves.luma = { points: [[0, 0], [0.45, 0.6], [1, 1]] };
    delete legacyCurves.parametric;
    const legacy = decodeSidecar(legacyRaw);
    expect(legacy.adjustments.curves.parametric).toEqual(parametricNeutral());
    expect(legacy.adjustments.curves.luma.points).toEqual([[0, 0], [0.45, 0.6], [1, 1]]);
  });

  it('derives luma points from a non-neutral record on load, and never from zeros', () => {
    const record: ParametricCurves = { highlights: 60, lights: 0, darks: 0, shadows: 0 };
    const decoded = decodeAdjustments({ curves: { parametric: record } });
    expect(decoded.curves.parametric).toEqual(record);
    expect(decoded.curves.luma.points).toEqual(parametricLumaPoints(record));

    // Zeros are the "manual curve / sliders untouched" state: a document the
    // user dragged must never be re-derived over on reopen.
    const manual = decodeAdjustments({
      curves: { parametric: parametricNeutral(), luma: { points: [[0, 0], [0.5, 0.8], [1, 1]] } },
    });
    expect(manual.curves.luma.points).toEqual([[0, 0], [0.5, 0.8], [1, 1]]);
    expect(syncParametricCurves(manual.curves)).toBe(manual.curves);
  });

  it('writes record and points together and forgets only the record on a manual edit', () => {
    const record: ParametricCurves = { highlights: 40, lights: -10, darks: 0, shadows: 15 };
    const edited = withParametricLuma(ADJUSTMENTS_DEFAULT, record);
    expect(edited.curves.parametric).toEqual(record);
    expect(edited.curves.luma.points).toEqual(parametricLumaPoints(record));
    expect(edited.curves.rgb).toBe(ADJUSTMENTS_DEFAULT.curves.rgb);

    const cleared = clearParametric(edited.curves);
    expect(cleared.parametric).toEqual(parametricNeutral());
    expect(cleared.luma).toBe(edited.curves.luma);
    expect(clearParametric(cleared)).toBe(cleared);

    // An agent patch that only moves a slider still reaches the same points.
    const patched = syncParametric({ ...edited, curves: { ...edited.curves, parametric: { ...parametricNeutral(), darks: -30 } } });
    expect(patched.curves.luma.points).toEqual(parametricLumaPoints({ ...parametricNeutral(), darks: -30 }));
  });
});
