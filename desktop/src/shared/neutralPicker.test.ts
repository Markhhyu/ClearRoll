// neutralPicker.test.ts — the eyedropper's inverse against the model the
// canvas really runs. The sample generator inverts the projection the two
// sliders describe (temperature trades red against blue, tint moves green to
// their mean), so the round trip below is the exact algebra, not a curve fit.
// The model cross-check against `layer2Uniforms` is what keeps the constants
// honest if the grade ever changes.
import { describe, expect, it } from 'vitest';
import { ADJUSTMENTS_DEFAULT, layer2Uniforms } from './adjustments';
import { applyGains, solveLayer2Neutral, type NeutralSolved } from './neutralPicker';

/** `layer2Uniforms`'s slopes: settings[1] = 1 + 0.18 t, settings[2] = 1 - 0.12 g. */
const TEMPERATURE_GAIN = 0.18;
const TINT_GAIN = 0.12;

/**
 * The pre-grade sample whose solve is exactly (`temperature`, `tint`), in UI
 * units: invert the projection. Temperature needs `p_b / p_r = A / C`; tint
 * then needs green at `k / B` so that `B = 1 - 0.12 g`. `level` is the linear
 * print value the neutral result lands on (a midtone by default).
 */
function castSample(temperature: number, tint: number, level = 0.3): [number, number, number] {
  const a = 1 + TEMPERATURE_GAIN * (temperature / 100);
  const b = 1 - TINT_GAIN * (tint / 100);
  const c = 1 - TEMPERATURE_GAIN * (temperature / 100);
  return [level * c, (level * a * c) / b, level * a];
}

/** Deterministic PRNG, so a failure here is always reproducible. */
function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let x = state;
    x = Math.imul(x ^ (x >>> 15), x | 1);
    x ^= x + Math.imul(x ^ (x >>> 7), x | 61);
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
}

function solved(sample: readonly [number, number, number]): NeutralSolved {
  const result = solveLayer2Neutral(sample);
  if (!result.ok) throw new Error(`expected a solution for [${sample.join(', ')}], got ${result.reason}`);
  return result;
}

/** The grade's first step must land all three channels on one value. */
function expectNeutral(rgb: readonly [number, number, number]) {
  const mean = (rgb[0] + rgb[1] + rgb[2]) / 3;
  const tolerance = 1e-9 * Math.max(1, Math.abs(mean));
  for (const channel of rgb) expect(Math.abs(channel - mean)).toBeLessThanOrEqual(tolerance);
}

describe('Layer 2 neutral picker', () => {
  it('uses the live grade model (layer2Uniforms wbGain), not a second copy', () => {
    for (const [temperature, tint] of [[0, 0], [37, -52], [100, -40], [-100, 100]]) {
      const uniforms = layer2Uniforms({ ...ADJUSTMENTS_DEFAULT, temperature: temperature!, tint: tint! });
      expect(applyGains([1, 1, 1], temperature!, tint!)).toEqual(uniforms.wbGain);
    }
    // Direction: +temperature lifts red and drops blue; +tint drops green.
    const warm = applyGains([1, 1, 1], 100, 0);
    expect(warm[0]).toBeCloseTo(1.18, 12);
    expect(warm[1]).toBe(1);
    expect(warm[2]).toBeCloseTo(0.82, 12);
    const magenta = applyGains([1, 1, 1], 0, 100);
    expect(magenta[0]).toBe(1);
    expect(magenta[1]).toBeCloseTo(0.88, 12);
    expect(magenta[2]).toBe(1);
    expect(applyGains([1, 1, 1], 0, 0)).toEqual([1, 1, 1]);
  });

  it('(a) recovers 2,000 random slider pairs and leaves every sample neutral', () => {
    const random = mulberry32(0x5eed);
    let maxError = 0;
    for (let i = 0; i < 2000; i++) {
      const temperature = Math.round((random() * 200 - 100)); // whole UI units
      const tint = Math.round((random() * 200 - 100));
      const level = 0.02 + random() * 4; // dim to bright linear print
      const sample = castSample(temperature, tint, level);
      const result = solved(sample);
      maxError = Math.max(maxError, Math.abs(result.temperature - temperature), Math.abs(result.tint - tint));
      expect(result.clamped).toBe(false);
      expect(Number.isInteger(result.temperature) && Number.isInteger(result.tint)).toBe(true);
      expectNeutral(applyGains(sample, result.temperature, result.tint));
    }
    // The algebra is exact; only the UI rounding stands between the pair and 0.
    expect(maxError).toBe(0);
  });

  it('(a) rounds a fractional truth to within one UI unit', () => {
    const random = mulberry32(0xbeef);
    let maxError = 0;
    for (let i = 0; i < 500; i++) {
      const temperature = (random() * 2 - 1) * 100;
      const tint = (random() * 2 - 1) * 100;
      const result = solved(castSample(temperature, tint, 0.05 + random() * 2));
      maxError = Math.max(maxError, Math.abs(result.temperature - temperature), Math.abs(result.tint - tint));
      expect(Math.abs(result.temperature - Math.round(temperature))).toBeLessThanOrEqual(1);
      expect(Math.abs(result.tint - Math.round(tint))).toBeLessThanOrEqual(1);
    }
    expect(maxError).toBeLessThanOrEqual(1);
  });

  it('matches the hand-calculated example in the module header', () => {
    // p = [0.5, 0.6, 0.7] → t = 0.2 / 0.216 = 0.9259 (+93 UI),
    // k = 0.58333, g = (1 - 0.58333 / 0.6) / 0.12 = 0.2315 (+23 UI).
    expect(solved([0.5, 0.6, 0.7])).toEqual({ ok: true, temperature: 93, tint: 23, clamped: false });
    // Whole UI units leave 0.15 % of the cast, as the header says.
    const corrected = applyGains([0.5, 0.6, 0.7], 93, 23);
    const mean = (corrected[0] + corrected[1] + corrected[2]) / 3;
    for (const channel of corrected) expect(Math.abs(channel - mean) / mean).toBeLessThan(0.002);
  });

  it('(b) refuses a near-zero channel as too-dark', () => {
    for (const sample of [
      [0, 0.4, 0.6],
      [0.4, 0, 0.6],
      [0.4, 0.6, 0],
      [5e-5, 0.4, 0.6],
      [-9e-5, -0.4, -0.6],
    ] as const) {
      // A black clip, a dead channel, or a signed near-zero cannot be balanced.
      expect(solveLayer2Neutral(sample)).toEqual({ ok: false, reason: 'too-dark' });
    }
  });

  it('(b) refuses a sample whose red and blue cancel out as degenerate', () => {
    for (const sample of [
      [0.5, 0.5, -0.5], // p_r + p_b = 0
      [2, 0.5, -2 + 5e-5], // |p_r + p_b| < 1e-4
      [-0.3, 0.4, 0.3 + 9e-5],
    ] as const) {
      expect(solveLayer2Neutral(sample)).toEqual({ ok: false, reason: 'degenerate' });
    }
  });

  it('(b) refuses a solution that would need more than ±150 as out-of-range', () => {
    for (const sample of [
      [0.01, 0.5, 1], // t = +5.45: nowhere near a neutral surface
      [0.5, 0.01, 0.5], // g = -408: green orders of magnitude below r/b
      [1, 0.5, 0.05], // t = -5.03
      [0.3, -0.3, 0.6], // green flips the sign of the target
    ] as const) {
      expect(solveLayer2Neutral(sample)).toEqual({ ok: false, reason: 'out-of-range' });
    }
    // A host sample that is not a number must never become a sidecar value.
    expect(solveLayer2Neutral([Number.NaN, 0.4, 0.6])).toEqual({ ok: false, reason: 'out-of-range' });
    expect(solveLayer2Neutral([0.4, Number.POSITIVE_INFINITY, 0.6])).toEqual({ ok: false, reason: 'out-of-range' });
  });

  it('(c) clamps an over-range solution to ±100 and flags it', () => {
    // t = +1.2 (blue cast beyond the slider), g = 0.
    expect(solved(castSample(120, 0))).toEqual({ ok: true, temperature: 100, tint: 0, clamped: true });
    // g = -1.2 (green cast), t = 0.
    expect(solved(castSample(0, -120))).toEqual({ ok: true, temperature: 0, tint: -100, clamped: true });
    // Both ends clamp at once.
    expect(solved(castSample(-140, 130))).toEqual({ ok: true, temperature: -100, tint: 100, clamped: true });
  });

  it('(c) writes ±100 without the clamp flag when the exact answer is exactly ±100', () => {
    expect(solved(castSample(100, -100))).toEqual({ ok: true, temperature: 100, tint: -100, clamped: false });
    expect(solved(castSample(-100, 100))).toEqual({ ok: true, temperature: -100, tint: 100, clamped: false });
  });

  it('(c) accepts exactly ±1.5 and refuses just beyond it', () => {
    // The guard is `> 1.5`, so the boundary itself is a (clamped) solution.
    expect(solved(castSample(150, 0))).toEqual({ ok: true, temperature: 100, tint: 0, clamped: true });
    expect(solved(castSample(0, -150))).toEqual({ ok: true, temperature: 0, tint: -100, clamped: true });
    expect(solveLayer2Neutral(castSample(150.2, 0))).toEqual({ ok: false, reason: 'out-of-range' });
    expect(solveLayer2Neutral(castSample(-150.2, 0))).toEqual({ ok: false, reason: 'out-of-range' });
    expect(solveLayer2Neutral(castSample(0, 151))).toEqual({ ok: false, reason: 'out-of-range' });
  });

  it('(d) writes 0/0 for a neutral sample, including a slightly noisy grey', () => {
    for (const sample of [
      [0.5, 0.5, 0.5],
      [0.02, 0.02, 0.02],
      [4, 4, 4],
      [0.5001, 0.5, 0.4999], // 5x5 mean noise on a grey card still writes nothing
    ] as const) {
      expect(solved(sample)).toEqual({ ok: true, temperature: 0, tint: 0, clamped: false });
    }
  });

  it('(e) a red-dominant sample solves cool (negative), a blue-dominant one warm', () => {
    const redCast = solved(castSample(-80, 0));
    expect(redCast.temperature).toBe(-80);
    expect(redCast.temperature).toBeLessThan(0);
    expect(redCast.tint).toBe(0);

    const blueCast = solved(castSample(80, 0));
    expect(blueCast.temperature).toBe(80);
    expect(blueCast.temperature).toBeGreaterThan(0);
    expect(blueCast.tint).toBe(0);
  });

  it('(e) refuses a mathematically pure primary: a zero channel is not a neutral surface', () => {
    // [1, 0, 0] has nothing to scale green with (g would be infinite), and the
    // contract calls any |channel| < 1e-4 too-dark. The direction test above
    // uses the strongest red/blue cast the ±100 slider can still correct.
    expect(solveLayer2Neutral([1, 0, 0])).toEqual({ ok: false, reason: 'too-dark' });
    expect(solveLayer2Neutral([0, 0, 1])).toEqual({ ok: false, reason: 'too-dark' });
  });
});
