import { describe, expect, it } from 'vitest';
import { bursts, measure, type Candidate } from './liveReview';
import { ADJUSTMENTS_DEFAULT } from './adjustments';
import { blend, loss, propose, signature } from './referenceGrade';

function row(path: string, value = 100, detail = 0): Candidate {
  const data = new Uint8ClampedArray(160 * 160 * 4);
  for (let i = 0; i < data.length; i++) data[i] = value + (Math.floor(i / 4) % 2 ? detail : -detail);
  return {
    entry: { path, folder: '/day', capturedAt: '2026:01:01 11:00:01', flag: 'none', label: 'none', rating: 0, edited: false },
    probe: measure(data, .75),
  };
}
describe('local burst review', () => {
  it('prefers detail, excludes rejects and does not cross scope, aspect or time boundaries', () => {
    const sharp = row('sharp', 100, 8), blurred = row('soft'), late = row('late'), other = row('folder');
    const wide = row('wide'), rejected = row('rejected'), unknown = row('unknown');
    late.entry.capturedAt = '2026-01-01T11:00:19';
    other.entry.folder = '/other';
    wide.probe.aspect = 1.5;
    rejected.entry.flag = 'reject';
    unknown.entry.capturedAt = undefined;
    const groups = bursts([sharp, blurred, late, other, wide, rejected, unknown, row('new', 180)], 15, 'balanced');
    expect(groups).toHaveLength(1);
    expect(groups[0]).toMatchObject({ keep: 'sharp', reject: ['soft'] });
  });
  it('protects every prior decision and never auto-rejects a whole group', () => {
    const items = ['edit', 'rated', 'label', 'pick', 'other'].map(n => row(n));
    items[0]!.entry.edited = true;
    items[1]!.entry.rating = 3;
    items[2]!.entry.label = 'blue';
    items[3]!.entry.flag = 'pick';
    expect(bursts(items, 10, 'strict')[0]?.reject).toEqual(['other']);
  });
  it('does not chain a gradual pose change into a single burst', () => {
    const items = [100, 110, 120, 130].map(v => row(String(v), v));
    expect(bursts(items, 10, 'balanced').map(g => g.keep)).toEqual(['100', '120']);
    expect(bursts(items, 10, 'strict')).toHaveLength(0);
  });
});

function look(r: number, g: number, b: number) {
  return signature({ data: new Uint8Array([r, g, b, 255]), width: 1, height: 1, colorSpace: 'srgb' });
}
describe('reference and personal grade', () => {
  const neutral = look(128, 128, 128), warm = look(190, 130, 80), cold = look(80, 130, 190);
  it('weights each set independently and retains unrelated controls', () => {
    const target = blend([warm, warm, warm], [cold], .5)!;
    expect(target.warmth).toBeCloseTo(0);
    expect(loss(warm, blend([warm], [cold], 0)!)).toBeCloseTo(0);
    const next = propose(ADJUSTMENTS_DEFAULT, neutral, warm, 1, {});
    expect(next.temperature).toBeGreaterThan(0);
    expect(next.curves).toBe(ADJUSTMENTS_DEFAULT.curves);
    expect(next.local).toBe(ADJUSTMENTS_DEFAULT.local);
    expect(propose(ADJUSTMENTS_DEFAULT, neutral, cold, 1, {}).temperature).toBeLessThan(0);
  });
  it('does not activate a disabled grade when no slider value changes', () => {
    const base = { ...ADJUSTMENTS_DEFAULT, enabled: false, exposure: 1.4, temperature: 25 };
    expect(propose(base, neutral, warm, 0, {})).toEqual(base);
    expect(propose(base, neutral, neutral, 1, {})).toEqual(base);
    expect(propose(base, neutral, null, 1, { exposure: 0, contrast: 0 })).toEqual(base);
    expect(propose(base, neutral, warm, 0, { exposure: 20 })).toMatchObject({
      enabled: true, exposure: 1.6, temperature: 25,
    });
    expect(propose({ ...base, exposure: 3 }, neutral, null, 1, { exposure: 20 })).toMatchObject({
      enabled: false, exposure: 3,
    });
  });

  it('respects zero strength, handles small manual corrections, and limits adjustments', () => {
    const base = { ...ADJUSTMENTS_DEFAULT, enabled: true, exposure: 2.95 };
    expect(propose(base, neutral, cold, 0, {})).toEqual(base);
    expect(propose(base, neutral, null, 1, { blackPoint: -15, contrast: 100, whitePoint: 90 }))
      .toMatchObject({ blackPoint: 0, contrast: 50, whitePoint: 50 });
    expect(propose(base, neutral, null, 1, { exposure: 20, tint: -4 })).toMatchObject({ exposure: 3, tint: -4 });
  });
});
