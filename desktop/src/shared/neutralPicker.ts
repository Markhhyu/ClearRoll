// neutralPicker.ts — the Layer 2 white-balance eyedropper's inverse: one
// pre-grade sample → the `adjustments.temperature/tint` that make it neutral.
//
// The forward model is the live grade's first step — `layer2Uniforms`'s
// `wbGain`, `spk_view_grade_linear.wgsl`'s `grade_0` (`rgb * settingRGB(1) *
// settings[4]`) and the host's `layer2_linear.slang` `grade()`
// (`rgb *= settingRGB(1) * settings[4]`). It multiplies the linear print
// per channel before contrast/highlights/... run; the exposure gain rides in
// the same multiply as a scalar, so it cannot break neutrality either way:
//
//   t = adjustments.temperature / 100, g = adjustments.tint / 100
//   gains = [1 + 0.18 t, 1 - 0.12 g, 1 - 0.18 t]
//   out   = [p_r (1 + 0.18 t), p_g (1 - 0.12 g), p_b (1 - 0.18 t)]
//
// So "neutral" means `p_r A = p_g B = p_b C`. Two sliders cannot satisfy three
// equalities for an arbitrary sample, and the two controls have fixed roles:
// temperature trades red against blue, tint moves only green. The picker
// therefore solves the projection the sliders describe — temperature
// equalises red against blue, then tint brings green to the arithmetic mean
// of that equalised pair:
//
//   t = (p_b - p_r) / (0.18 (p_r + p_b))
//   k = (p_r (1 + 0.18 t) + p_b (1 - 0.18 t)) / 2   // = p_r A = p_b C
//   g = (1 - k / p_g) / 0.12
//
// Hand check with p = [0.5, 0.6, 0.7] (a cool/blue-ish grey):
//   t = (0.7 - 0.5) / (0.18 * 1.2) = 0.2 / 0.216 = 0.9259 → +92.6 UI
//   A = 1.1667, C = 0.8333, k = (0.5 * 1.1667 + 0.7 * 0.8333) / 2 = 0.58333
//   g = (1 - 0.58333 / 0.6) / 0.12 = 0.2315 → +23.1 UI
// so the write is temperature 93, tint 23, and applyGains(p, 93, 23) =
// [0.58370, 0.58344, 0.58282] — neutral to the 0.15 % the integer sliders left.
//
// Both results are clamped to the sliders' ±100 and rounded to whole UI units;
// `clamped` says the exact answer was outside the sliders, so the pixel stays
// slightly off after the write. A solution beyond ±1.5 (UI ±150) is refused
// instead of pinned: at that magnitude the sample was not a neutral surface
// (a coloured object, not a grey card) and writing ±100 would only pretend.
//
// Pure: no host call, no store, no React. The caller samples the host's
// pre-grade linear print (`sample_linear_print`) and applies the result via
// `setAdjustments`. The two gain slopes are cross-checked against
// `layer2Uniforms` in neutralPicker.test.ts so a model change cannot drift.

export type NeutralRefusal = 'too-dark' | 'degenerate' | 'out-of-range';

export interface NeutralSolved {
  ok: true;
  /** `adjustments.temperature`: whole UI units, -100…100. */
  temperature: number;
  /** `adjustments.tint`: whole UI units, -100…100. */
  tint: number;
  /** The exact answer was outside ±100 and was clamped to the slider limit. */
  clamped: boolean;
}

export interface NeutralRefused {
  ok: false;
  reason: NeutralRefusal;
}

export type NeutralSolution = NeutralSolved | NeutralRefused;

/** `layer2Uniforms`'s `wbGain` slopes (`settings[1…3]` of the grade block). */
const TEMPERATURE_GAIN = 0.18;
const TINT_GAIN = 0.12;
/** A channel this close to zero cannot be divided by or balanced against. */
const MIN_SAMPLE = 1e-4;
/** UI slider limit (`LAYER2_RANGES.temperature` / `.tint`). */
const UI_LIMIT = 100;
/** Beyond this the sample cannot be a neutral surface; the UI cannot fix it. */
const MAX_SOLVE = 1.5;
/** Keeps exactly ±1.5 on the accepted side despite float round-trip noise. */
const RANGE_EPSILON = 1e-9;
/** Same for the clamp flag: an exact ±100 is not "clamped", it just fits. */
const UI_EPSILON = 1e-9;

/**
 * The grade's first step in UI units: `rgb * wbGain`. Exported so callers and
 * tests can check that a solved pair really lands on a neutral pixel, and so a
 * preview can show the result before the render round trip.
 */
export function applyGains(
  rgb: readonly [number, number, number],
  temperature: number,
  tint: number,
): [number, number, number] {
  const t = temperature / 100;
  const g = tint / 100;
  return [
    rgb[0] * (1 + TEMPERATURE_GAIN * t),
    rgb[1] * (1 - TINT_GAIN * g),
    rgb[2] * (1 - TEMPERATURE_GAIN * t),
  ];
}

/** `Math.round` that never returns `-0`: a UI zero should serialise as `0`. */
function uiRound(value: number): number {
  const rounded = Math.round(value);
  return rounded === 0 ? 0 : rounded;
}

const clampUi = (value: number) => Math.min(UI_LIMIT, Math.max(-UI_LIMIT, value));

/**
 * One sample of the pre-grade linear print → the temperature/tint pair that
 * neutralises it, or a structured refusal. The sample is the colour *before*
 * the WB gains: a pixel of the host's linear print, not of the display-encoded
 * canvas. Values are linear ProPhoto floats, so they may be negative or >1;
 * the model is multiplicative, so a signed sample is fine as long as it can be
 * balanced (out-of-gamut samples usually fail `out-of-range`).
 */
export function solveLayer2Neutral(rgb: readonly [number, number, number]): NeutralSolution {
  const [red, green, blue] = rgb;
  // A non-finite sample can never become a finite adjustment. Reported with the
  // range refusal (the only reason that means "not a usable neutral sample")
  // rather than leaking NaN into the sidecar.
  if (!Number.isFinite(red) || !Number.isFinite(green) || !Number.isFinite(blue)) {
    return { ok: false, reason: 'out-of-range' };
  }
  if (Math.abs(red) < MIN_SAMPLE || Math.abs(green) < MIN_SAMPLE || Math.abs(blue) < MIN_SAMPLE) {
    return { ok: false, reason: 'too-dark' };
  }
  const redBlue = red + blue;
  if (Math.abs(redBlue) < MIN_SAMPLE) return { ok: false, reason: 'degenerate' };

  // Temperature only has to balance the red and blue ends: p_r A = p_b C.
  const t = (blue - red) / (TEMPERATURE_GAIN * redBlue);
  const neutral = (red * (1 + TEMPERATURE_GAIN * t) + blue * (1 - TEMPERATURE_GAIN * t)) / 2;
  // `neutral` is the level green has to reach: p_g B = neutral.
  const g = (1 - neutral / green) / TINT_GAIN;
  if (
    !Number.isFinite(t) || !Number.isFinite(g)
    || Math.abs(t) > MAX_SOLVE + RANGE_EPSILON || Math.abs(g) > MAX_SOLVE + RANGE_EPSILON
  ) {
    return { ok: false, reason: 'out-of-range' };
  }

  const tUi = t * 100;
  const gUi = g * 100;
  return {
    ok: true,
    temperature: uiRound(clampUi(tUi)),
    tint: uiRound(clampUi(gUi)),
    clamped: Math.abs(tUi) > UI_LIMIT + UI_EPSILON || Math.abs(gUi) > UI_LIMIT + UI_EPSILON,
  };
}
