// adjustments.ts — Layer 2: the scan-side grade (white balance on the scan,
// exposure, curves, colour balance, vignette). A port of
// `Model/Adjustments.swift`, `Model/CurveMath.swift` and the `layer2` kernel
// of `Canvas/Shaders.metal`.
//
// The native host applies Layer 2 in encoded ProPhoto RGB on the GPU.
// `applyLayer2` below remains the CPU reference for tests and the browser
// mock; the canvas shader retains it for legacy unprocessed frames.
// Order is fixed:
//
//   white balance → exposure/contrast/brightness → highlights/shadows
//   → black/white point → saturation → colour balance → curves → vignette

import { clamp } from './params.ts';
import { LAYER2_DEFAULTS } from './params.generated.ts';
import {
  decodeDodgeBurn,
  decodeLocalAdjustments,
  dodgeBurnActive,
  type DodgeBurnLayer,
  type LocalAdjustment,
} from './localAdjust.ts';

export interface ColorZone {
  hue: number;
  saturation: number;
  luminance: number;
}
export interface ColorBalance {
  master: ColorZone;
  shadows: ColorZone;
  midtones: ColorZone;
  highlights: ColorZone;
}
export interface Vignette {
  amount: number;
  midpoint: number;
}
export type CurvePoint = [number, number];
export interface Curve {
  points: CurvePoint[];
}
export type CurveChannel = 'rgb' | 'luma' | 'red' | 'green' | 'blue';
export const CURVE_CHANNELS: CurveChannel[] = ['rgb', 'luma', 'red', 'green', 'blue'];
export type CurveSet = Record<CurveChannel, Curve>;

// ------------------------------------------------------------- HSL mixer
//
// WP-3D Layer 2 hue-band mixer: eight named hue bands, each with an
// independent hue rotation, saturation and luminance offset in percent. The
// wire shape is `adjustments.hsl = { hue, sat, lum }`, three `-100…100` arrays
// in band order below; a missing array, slot or whole mixer reads as zero.
//
// The band order *is* the uniform order: `settings[32 + band * 3 + {0,1,2}]`
// in `layer2Settings`. Placement of the mixer in the kernel's step order and
// the Oklch window live in the single source
// (`engine/src/shaders/shared/layer2_linear.slang`); this module owns the wire
// values, the clamping and the uniform slots, so kernel and client cannot
// drift apart. `layer2Tone` below is still the port of the pre-mixer steps: an
// all-zero mixer is a no-op there, which is what keeps old documents exact.

/** The eight hue bands, in uniform order. Renaming or reordering a band moves
 *  every stored mixer value, so this list is a wire contract, not a UI label. */
export const HSL_BANDS = ['red', 'orange', 'yellow', 'green', 'cyan', 'blue', 'purple', 'magenta'] as const;
export type HslBand = (typeof HSL_BANDS)[number];
/** Eight bands × three channels is the 24 floats the kernel reads. */
export const HSL_BAND_COUNT = HSL_BANDS.length;
/** Wire range of every mixer value, in percent (`-HSL_RANGE…HSL_RANGE`). */
export const HSL_RANGE = 100;

/**
 * The wire mixer. Every array is exactly {@link HSL_BAND_COUNT} long after
 * decoding (`normalizeHsl`): missing slots are 0 and extra ones are dropped.
 * All 24 zeros is the bypass, and it is what documents written before the
 * mixer existed decode to.
 */
export interface HslMix {
  hue: number[];
  sat: number[];
  lum: number[];
}

/** A fresh all-zero mixer: the default, and the state an old document keeps. */
export function hslNeutral(): HslMix {
  return { hue: hslBands(), sat: hslBands(), lum: hslBands() };
}

function hslBands(): number[] {
  return new Array<number>(HSL_BAND_COUNT).fill(0);
}

const hslBandList = (values: unknown): unknown[] => (Array.isArray(values) ? values : []);

const hslBandsNeutral = (values: unknown): boolean => !Array.isArray(values) || values.every((v) => v === 0);

/**
 * True when the mixer is absent or every one of its 24 values is zero — the
 * state that must stay bit-exact for older documents. An absent mixer has to
 * read as neutral: presets and sidecars written before WP-3D carry no `hsl`,
 * and a preset applies its adjustments wholesale.
 */
export function hslIsNeutral(hsl: HslMix | null | undefined): boolean {
  return !hsl || (hslBandsNeutral(hsl.hue) && hslBandsNeutral(hsl.sat) && hslBandsNeutral(hsl.lum));
}

export interface Adjustments {
  enabled: boolean;
  temperature: number;
  tint: number;
  exposure: number;
  contrast: number;
  brightness: number;
  saturation: number;
  highlights: number;
  shadows: number;
  blackPoint: number;
  whitePoint: number;
  /** WP-3D hue-band mixer; eight bands of `-100…100`, zeros = bypass. */
  hsl: HslMix;
  curves: CurveSet;
  colorBalance: ColorBalance;
  vignette: Vignette;
  /** Masked local grades; applied by the native host after Layer 2. */
  local?: LocalAdjustment[];
  /**
   * WP-3E print-side optical dodge/burn. Each layer carries a mask shape and a
   * paper exposure change in stops; the host applies it *before* the paper's
   * H&D curve, so the print rolls off on the paper's own shoulder instead of
   * clipping in the already-rendered pixels like `local[].exposure` does.
   * Absent means none, and that is what a document written before WP-3E has.
   */
  dodgeBurn?: DodgeBurnLayer[];
}

const ZONE: ColorZone = { hue: 0, saturation: 0, luminance: 0 };
export const CURVE_IDENTITY: Curve = {
  points: [
    [0, 0],
    [1, 1],
  ],
};
export const CURVES_IDENTITY: CurveSet = {
  rgb: CURVE_IDENTITY,
  luma: CURVE_IDENTITY,
  red: CURVE_IDENTITY,
  green: CURVE_IDENTITY,
  blue: CURVE_IDENTITY,
};
export const ADJUSTMENTS_DEFAULT: Adjustments = {
  ...LAYER2_DEFAULTS,
  hsl: hslNeutral(),
  curves: CURVES_IDENTITY,
  colorBalance: { master: ZONE, shadows: ZONE, midtones: ZONE, highlights: ZONE },
  vignette: { amount: 0, midpoint: 50 },
  local: [],
  dodgeBurn: [],
};

export const curveIsIdentity = (c: Curve) =>
  c.points.length === 2 && c.points[0]![0] === 0 && c.points[0]![1] === 0 && c.points[1]![0] === 1 && c.points[1]![1] === 1;
export const curvesIdentity = (s: CurveSet) => CURVE_CHANNELS.every((k) => curveIsIdentity(s[k]));
export const zoneNeutral = (z: ColorZone) => z.saturation === 0 && z.luminance === 0;

export function isNeutral(a: Adjustments): boolean {
  return (
    a.temperature === 0 &&
    a.tint === 0 &&
    a.exposure === 0 &&
    a.contrast === 0 &&
    a.brightness === 0 &&
    a.saturation === 0 &&
    a.highlights === 0 &&
    a.shadows === 0 &&
    a.blackPoint === 0 &&
    a.whitePoint === 0 &&
    hslIsNeutral(a.hsl) &&
    curvesIdentity(a.curves) &&
    zoneNeutral(a.colorBalance.master) &&
    zoneNeutral(a.colorBalance.shadows) &&
    zoneNeutral(a.colorBalance.midtones) &&
    zoneNeutral(a.colorBalance.highlights) &&
    a.vignette.amount === 0 &&
    (a.local?.length ?? 0) === 0 &&
    (a.dodgeBurn?.length ?? 0) === 0
  );
}

/**
 * Wire shape for the native host. The webview, the sidecar and the presets keep
 * the masked grades under `local`; the host parses them from
 * `adjustments.localAdjustments` (`engine/host/local_adjust.cpp`). Sending the
 * wrong key is not an error the host can report: an unknown key is simply
 * ignored, so the whole layer silently turns into a no-op. Every payload that
 * crosses to the host must go through this one mapping.
 *
 * The print-side dodge/burn list travels as `adjustments.opticalDodgeBurn`, and
 * only while it can still change a pixel: a document without the feature — or
 * with every layer hidden at 0 EV — sends byte for byte the payload it sent
 * before WP-3E, so the host takes its unchanged path and the pixels stay
 * bit-identical.
 */
export function wireAdjustments(a: Adjustments): Record<string, unknown> {
  const { local, dodgeBurn, ...rest } = a;
  return {
    ...rest,
    localAdjustments: local ?? [],
    ...(dodgeBurnActive(dodgeBurn) ? { opticalDodgeBurn: dodgeBurn } : {}),
  };
}

/**
 * Write the print-side list. An empty list drops the key entirely, so a
 * document that never used dodge/burn — or one whose last layer was removed —
 * round-trips through the sidecar byte for byte as it was written.
 */
export function withDodgeBurn(a: Adjustments, layers: DodgeBurnLayer[]): Adjustments {
  if (layers.length > 0) return { ...a, dodgeBurn: layers };
  const { dodgeBurn: _absent, ...rest } = a;
  return rest;
}

// ------------------------------------------------------------------ curves

/** Monotone cubic (Fritsch–Carlson), as CurveMath.swift `evaluate`. */
export function evaluateCurve(c: Curve, x: number): number {
  const p = c.points;
  const n = p.length;
  if (n < 2) return x;
  if (x <= p[0]![0]) return p[0]![1];
  if (x >= p[n - 1]![0]) return p[n - 1]![1];
  const d: number[] = [];
  for (let i = 0; i < n - 1; i++) {
    const dx = Math.max(p[i + 1]![0] - p[i]![0], 1e-6);
    d.push((p[i + 1]![1] - p[i]![1]) / dx);
  }
  const m: number[] = new Array(n).fill(0);
  m[0] = d[0]!;
  m[n - 1] = d[n - 2]!;
  for (let i = 1; i < n - 1; i++) m[i] = d[i - 1]! * d[i]! <= 0 ? 0 : (d[i - 1]! + d[i]!) / 2;
  for (let i = 0; i < n - 1; i++) {
    if (d[i] === 0) continue;
    const a = m[i]! / d[i]!;
    const b = m[i + 1]! / d[i]!;
    const s = a * a + b * b;
    if (s > 9) {
      const t = 3 / Math.sqrt(s);
      m[i] = t * a * d[i]!;
      m[i + 1] = t * b * d[i]!;
    }
  }
  let i = 0;
  while (i < n - 2 && x > p[i + 1]![0]) i++;
  const h = Math.max(p[i + 1]![0] - p[i]![0], 1e-6);
  const t = (x - p[i]![0]) / h;
  const t2 = t * t;
  const t3 = t2 * t;
  const y =
    (2 * t3 - 3 * t2 + 1) * p[i]![1] +
    (t3 - 2 * t2 + t) * h * m[i]! +
    (-2 * t3 + 3 * t2) * p[i + 1]![1] +
    (t3 - t2) * h * m[i + 1]!;
  return clamp(y, 0, 1);
}

export const CURVE_TABLE_SIZE = 256;

/** Five rows: rgb, luma, red, green, blue (the shader's layout, and the Decode
 *  curve's wire order). `size` defaults to the Layer 2 kernel's table. */
export function curveTables(s: CurveSet, size = CURVE_TABLE_SIZE): Float32Array {
  const out = new Float32Array(size * 5);
  CURVE_CHANNELS.forEach((ch, row) => {
    for (let i = 0; i < size; i++) out[row * size + i] = evaluateCurve(s[ch], i / (size - 1));
  });
  return out;
}

export function insertPoint(c: Curve, x: number, y: number): { curve: Curve; index: number } {
  const q: CurvePoint = [clamp(x, 0, 1), clamp(y, 0, 1)];
  let i = c.points.findIndex((p) => p[0] > q[0]);
  if (i < 0) i = c.points.length;
  const points = [...c.points.slice(0, i), q, ...c.points.slice(i)];
  return { curve: { points }, index: i };
}

export function movePoint(c: Curve, i: number, x: number, y: number): Curve {
  if (i < 0 || i >= c.points.length) return c;
  const points = c.points.map((p) => [p[0], p[1]] as CurvePoint);
  let qx = clamp(x, 0, 1);
  const qy = clamp(y, 0, 1);
  if (i === 0) qx = 0;
  else if (i === points.length - 1) qx = 1;
  else {
    const lo = points[i - 1]![0] + 0.01;
    const hi = points[i + 1]![0] - 0.01;
    qx = clamp(qx, Math.min(lo, hi), Math.max(lo, hi));
  }
  points[i] = [qx, qy];
  return { points };
}

export function removePoint(c: Curve, i: number): Curve {
  if (c.points.length <= 2 || i <= 0 || i >= c.points.length - 1) return c;
  return { points: c.points.filter((_, j) => j !== i) };
}

// ---------------------------------------------------------------- uniforms

/** `pow(0.18, 1/1.8)` — mid-grey through ROMM γ1.8 (RFC-018 D1). */
export const PROPHOTO_MID_GREY = 0.3857;
/** The same through the sRGB curve — what the canvas's sRGB frame carries. */
export const SRGB_MID_GREY = 0.4614;

export interface Layer2Uniforms {
  wbGain: [number, number, number];
  exposureGain: number;
  contrast: number;
  brightness: number;
  saturation: number;
  highlights: number;
  shadows: number;
  blackPoint: number;
  whitePoint: number;
  cbMaster: [number, number, number];
  cbShadows: [number, number, number];
  cbMidtones: [number, number, number];
  cbHighlights: [number, number, number];
  cbLum: [number, number, number, number];
  /** 24 mixer values in uniform order: `hsl[band * 3 + {0,1,2}]` is hue,
   *  sat, lum of `HSL_BANDS[band]`, each `/ 100`. */
  hsl: number[];
  vignetteAmount: number;
  vignetteMidpoint: number;
  midGrey: number;
  curvesActive: boolean;
  enabled: boolean;
}

function zoneOffset(z: ColorZone): [number, number, number] {
  const h = (z.hue * Math.PI) / 180;
  const s = z.saturation * 0.25;
  return [Math.cos(h) * s, Math.cos(h - (2 * Math.PI) / 3) * s, Math.cos(h + (2 * Math.PI) / 3) * s];
}

const hslValue = (values: unknown, band: number): number => {
  const source = hslBandList(values);
  return clamp(num(source[band], 0), -HSL_RANGE, HSL_RANGE) / HSL_RANGE;
};

/**
 * The mixer as the kernel reads it: 24 band-major values in `-1…1`. Missing
 * or malformed input yields zeros, so an old document's block is all zero even
 * though its `adjustments` never had an `hsl` key.
 */
export function hslUniformValues(hsl: HslMix | null | undefined): number[] {
  const out = new Array<number>(HSL_BAND_COUNT * 3).fill(0);
  for (let band = 0; band < HSL_BAND_COUNT; band++) {
    out[band * 3] = hslValue(hsl?.hue, band);
    out[band * 3 + 1] = hslValue(hsl?.sat, band);
    out[band * 3 + 2] = hslValue(hsl?.lum, band);
  }
  return out;
}

/**
 * One wire band list → exactly {@link HSL_BAND_COUNT} values in
 * `-HSL_RANGE…HSL_RANGE`. Missing slots read as 0 and extra ones are dropped,
 * so a short, long or malformed array can never shift a band into another
 * hue or leak a non-finite value into the uniform block.
 */
export function normalizeHslBands(values: unknown): number[] {
  const source = hslBandList(values);
  const out = new Array<number>(HSL_BAND_COUNT);
  for (let i = 0; i < HSL_BAND_COUNT; i++) out[i] = clamp(num(source[i], 0), -HSL_RANGE, HSL_RANGE);
  return out;
}

/** The whole wire mixer, clamped and padded; absent or junk decodes to zeros. */
export function normalizeHsl(value: unknown): HslMix {
  const o = obj(value);
  return { hue: normalizeHslBands(o.hue), sat: normalizeHslBands(o.sat), lum: normalizeHslBands(o.lum) };
}

/**
 * The per-frame uniform block. `midGrey` follows the encoding of the pixels
 * the grade runs on: the canvas shows sRGB-encoded frames (the host's
 * `display: "srgb"`), an export grades the recipe's space.
 */
export function layer2Uniforms(a: Adjustments, midGrey = SRGB_MID_GREY): Layer2Uniforms {
  const t = a.temperature / 100;
  const g = a.tint / 100;
  const cb = a.colorBalance;
  return {
    wbGain: [1 + 0.18 * t, 1 - 0.12 * g, 1 - 0.18 * t],
    exposureGain: Math.pow(2, a.exposure),
    contrast: a.contrast / 100,
    brightness: a.brightness / 100,
    saturation: 1 + a.saturation / 100,
    highlights: a.highlights / 100,
    shadows: a.shadows / 100,
    blackPoint: a.blackPoint / 100,
    whitePoint: a.whitePoint / 100,
    cbMaster: zoneOffset(cb.master),
    cbShadows: zoneOffset(cb.shadows),
    cbMidtones: zoneOffset(cb.midtones),
    cbHighlights: zoneOffset(cb.highlights),
    cbLum: [cb.master.luminance * 0.25, cb.shadows.luminance * 0.25, cb.midtones.luminance * 0.25, cb.highlights.luminance * 0.25],
    hsl: hslUniformValues(a.hsl),
    vignetteAmount: a.vignette.amount / 100,
    vignetteMidpoint: a.vignette.midpoint / 100,
    midGrey,
    curvesActive: !curvesIdentity(a.curves),
    enabled: a.enabled,
  };
}

/** Floats in one Layer 2 settings block. */
export const LAYER2_SETTINGS_FLOATS = 64;
/** Where the 24 mixer values start inside that block. */
export const LAYER2_HSL_OFFSET = 32;
/** First reserved float after the mixer (`settings[56…63]` stay zero). */
export const LAYER2_RESERVED_OFFSET = 56;

/**
 * The settings block the Layer 2 compute kernels read — the WebGPU live grade
 * (`spk_view_grade_linear.wgsl`) and the host's `layer2_linear.slang`.
 *
 *  0…31  the pre-WP-3D block in its original order, so an all-zero mixer
 *        reproduces the old floats exactly;
 * 32…55  the mixer: `settings[32 + band * 3 + {0,1,2}]` = hue, sat, lum of
 *        `HSL_BANDS[band]`, each `/ 100` (`-1…1`);
 * 56…63  reserved zeros, kept at 0 so a later mixer channel can join without
 *        moving the block again.
 */
export function layer2Settings(a: Adjustments, midGrey = SRGB_MID_GREY): Float32Array {
  const u = layer2Uniforms(a, midGrey);
  const out = new Float32Array(LAYER2_SETTINGS_FLOATS);
  out.set([
    +u.enabled, ...u.wbGain, u.exposureGain, u.contrast, u.brightness, u.saturation,
    u.highlights, u.shadows, u.blackPoint, u.whitePoint, 0, u.vignetteAmount,
    u.vignetteMidpoint, +u.curvesActive, ...u.cbMaster, ...u.cbShadows, ...u.cbMidtones,
    ...u.cbHighlights, ...u.cbLum,
  ]);
  out.set(u.hsl, LAYER2_HSL_OFFSET);
  return out;
}

const luma = (r: number, g: number, b: number) => 0.2126 * r + 0.7152 * g + 0.0722 * b;
const sat = (v: number) => clamp(v, 0, 1);

export function tonePosition(l: number, midGrey: number): number {
  let m = sat(midGrey);
  if (m <= 0 || m >= 1) m = 0.5;
  return l <= m ? (0.5 * l) / m : 0.5 + (0.5 * (l - m)) / (1 - m);
}

/** `layer2Tone` — steps 1–6. In/out: one pixel, encoded 0…1. */
export function layer2Tone(c: [number, number, number], u: Layer2Uniforms): [number, number, number] {
  let [r, g, b] = c;
  r *= u.wbGain[0];
  g *= u.wbGain[1];
  b *= u.wbGain[2];
  if (u.exposureGain !== 1) {
    r = Math.pow(Math.pow(Math.max(r, 0), 2.2) * u.exposureGain, 1 / 2.2);
    g = Math.pow(Math.pow(Math.max(g, 0), 2.2) * u.exposureGain, 1 / 2.2);
    b = Math.pow(Math.pow(Math.max(b, 0), 2.2) * u.exposureGain, 1 / 2.2);
  }
  if (u.contrast !== 0) {
    const k = 1 + u.contrast * 1.2;
    r = (r - u.midGrey) * k + u.midGrey;
    g = (g - u.midGrey) * k + u.midGrey;
    b = (b - u.midGrey) * k + u.midGrey;
  }
  if (u.brightness !== 0) {
    const e = 1 / (1 + u.brightness * 0.8);
    r = Math.pow(Math.max(r, 0), e);
    g = Math.pow(Math.max(g, 0), e);
    b = Math.pow(Math.max(b, 0), e);
  }
  let l = tonePosition(luma(r, g, b), u.midGrey);
  if (u.shadows !== 0) {
    let w = 1 - l;
    w = w * w;
    r += u.shadows * 0.25 * w * (1 - r);
    g += u.shadows * 0.25 * w * (1 - g);
    b += u.shadows * 0.25 * w * (1 - b);
  }
  if (u.highlights !== 0) {
    const w = l * l;
    const k = u.highlights * 0.25 * w;
    if (u.highlights > 0) {
      r += k * (1 - r);
      g += k * (1 - g);
      b += k * (1 - b);
    } else {
      r += k * r;
      g += k * g;
      b += k * b;
    }
  }
  const span = Math.max(1 - u.blackPoint - u.whitePoint, 0.05);
  r = (r - u.blackPoint) / span;
  g = (g - u.blackPoint) / span;
  b = (b - u.blackPoint) / span;
  l = luma(r, g, b);
  r = l + (r - l) * u.saturation;
  g = l + (g - l) * u.saturation;
  b = l + (b - l) * u.saturation;
  const ls = sat(tonePosition(l, u.midGrey));
  const wS = (1 - ls) * (1 - ls);
  const wH = ls * ls;
  const wM = Math.max(1 - wS - wH, 0);
  const off = (i: 0 | 1 | 2) => u.cbMaster[i] + u.cbShadows[i] * wS + u.cbMidtones[i] * wM + u.cbHighlights[i] * wH;
  const lum = 1 + u.cbLum[0] + u.cbLum[1] * wS + u.cbLum[2] * wM + u.cbLum[3] * wH;
  return [(r + off(0)) * lum, (g + off(1)) * lum, (b + off(2)) * lum];
}

function lookup(tables: Float32Array, x: number, row: number): number {
  // Linear between table entries, clamped — the shader's linear sampler.
  const n = CURVE_TABLE_SIZE;
  const f = sat(x) * (n - 1);
  const i = Math.floor(f);
  const j = Math.min(i + 1, n - 1);
  const t = f - i;
  return tables[row * n + i]! * (1 - t) + tables[row * n + j]! * t;
}

function smoothstep(e0: number, e1: number, x: number) {
  const t = sat((x - e0) / (e1 - e0));
  return t * t * (3 - 2 * t);
}

/**
 * One pixel through the whole layer (steps 1–9), `suv` its place on the
 * *print* (the vignette is the print's, before geometry — as the canvas
 * shader and the Mac's `layer2` kernel do).
 */
export function layer2Pixel(
  rgb: [number, number, number],
  u: Layer2Uniforms,
  tables: Float32Array | null,
  sx: number,
  sy: number,
): [number, number, number] {
  if (!u.enabled) return rgb;
  let [r, g, b] = layer2Tone(rgb, u);
  if (tables) {
    r = sat(r);
    g = sat(g);
    b = sat(b);
    const ly = luma(r, g, b);
    const ly2 = lookup(tables, ly, 1);
    const k = ly > 1e-4 ? ly2 / ly : 1;
    r = sat(r * k);
    g = sat(g * k);
    b = sat(b * k);
    r = lookup(tables, r, 0);
    g = lookup(tables, g, 0);
    b = lookup(tables, b, 0);
    r = lookup(tables, r, 2);
    g = lookup(tables, g, 3);
    b = lookup(tables, b, 4);
  }
  if (u.vignetteAmount !== 0) {
    const d = Math.hypot((sx - 0.5) * 2, (sy - 0.5) * 2);
    const fall = smoothstep(u.vignetteMidpoint * 1.2, 1.5, d);
    const k = 1 + u.vignetteAmount * fall * 0.9;
    r *= k;
    g *= k;
    b *= k;
  }
  return [sat(r), sat(g), sat(b)];
}

/** The whole layer on an RGBA float buffer (0…1), in place — a print, before geometry. */
export function applyLayer2(data: Float32Array, width: number, height: number, a: Adjustments, midGrey: number): void {
  const u = layer2Uniforms(a, midGrey);
  if (!u.enabled) return;
  const tables = u.curvesActive ? curveTables(a.curves) : null;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const i = (y * width + x) * 4;
      const [r, g, b] = layer2Pixel([data[i]!, data[i + 1]!, data[i + 2]!], u, tables, (x + 0.5) / width, (y + 0.5) / height);
      data[i] = r;
      data[i + 1] = g;
      data[i + 2] = b;
    }
  }
}

function obj(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
}
const num = (v: unknown, d: number) => (typeof v === 'number' && Number.isFinite(v) ? v : d);

function decodeCurve(v: unknown): Curve {
  const pts = obj(v).points;
  if (!Array.isArray(pts) || pts.length < 2) return CURVE_IDENTITY;
  const points: CurvePoint[] = [];
  for (const p of pts) {
    // Swift encodes CGPoint as [x, y]; accept {x, y} too.
    if (Array.isArray(p) && p.length === 2) points.push([num(p[0], 0), num(p[1], 0)]);
    else if (p && typeof p === 'object') points.push([num((p as Record<string, unknown>).x, 0), num((p as Record<string, unknown>).y, 0)]);
  }
  return points.length >= 2 ? { points } : CURVE_IDENTITY;
}

function decodeZone(v: unknown): ColorZone {
  const o = obj(v);
  return { hue: num(o.hue, 0), saturation: num(o.saturation, 0), luminance: num(o.luminance, 0) };
}

export function decodeAdjustments(raw: unknown): Adjustments {
  const o = obj(raw);
  const d = ADJUSTMENTS_DEFAULT;
  const c = obj(o.curves);
  const cb = obj(o.colorBalance);
  const v = obj(o.vignette);
  return {
    enabled: typeof o.enabled === 'boolean' ? o.enabled : true,
    temperature: num(o.temperature, d.temperature),
    tint: num(o.tint, d.tint),
    exposure: num(o.exposure, d.exposure),
    contrast: num(o.contrast, d.contrast),
    brightness: num(o.brightness, d.brightness),
    saturation: num(o.saturation, d.saturation),
    highlights: num(o.highlights, d.highlights),
    shadows: num(o.shadows, d.shadows),
    blackPoint: num(o.blackPoint, d.blackPoint),
    whitePoint: num(o.whitePoint, d.whitePoint),
    hsl: normalizeHsl(o.hsl),
    curves: {
      rgb: decodeCurve(c.rgb),
      luma: decodeCurve(c.luma),
      red: decodeCurve(c.red),
      green: decodeCurve(c.green),
      blue: decodeCurve(c.blue),
    },
    colorBalance: {
      master: decodeZone(cb.master),
      shadows: decodeZone(cb.shadows),
      midtones: decodeZone(cb.midtones),
      highlights: decodeZone(cb.highlights),
    },
    vignette: { amount: num(v.amount, 0), midpoint: num(v.midpoint, 50) },
    local: decodeLocalAdjustments(o.local),
    dodgeBurn: decodeDodgeBurn(o.dodgeBurn),
  };
}
