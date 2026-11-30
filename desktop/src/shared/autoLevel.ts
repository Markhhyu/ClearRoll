// autoLevel.ts — "auto level": measure the frame's own horizon (or a vertical)
// and return the straighten angle that levels it. Pure — no DOM, no React — so
// vitest can hand it a synthetic frame.
//
// While the crop tool is up, session.ts renders with GEOMETRY_DEFAULT, so
// `frameImages.print` is the whole frame in source orientation. The angle here
// is therefore in source space and in `geometry.straightenAngle`'s sign: it
// goes straight into `straightened`.
//
// Detection is a weighted Hough over near-horizontal and near-vertical edges:
//   stride-downsample to a 720 px long edge -> grey -> 3x3 blur -> Sobel ->
//   coarse projection sweep, +-20 deg in 0.5 deg bins -> the winning line's
//   rho -> fine sweep, +-1.5 deg around it in 0.02 deg bins, over that line's
//   own pixels.
//
// The angle comes from where the edge *positions* line up, not from each
// pixel's gradient direction: a 3 deg horizon quantised onto whole rows has a
// vertical gradient almost everywhere, so a direction histogram would call it
// level. Confidence is the winning line's share of all edge weight, so noise
// and symmetric texture are refused rather than turning the frame.

export interface LevelImage {
  width: number;
  height: number;
  /** Tight rgba8 or little-endian UNORM16 rows, top-first (an RgbaImage). */
  data: Uint8Array;
  format?: 'rgba8' | 'rgba16';
  /** Bytes per row when the caller's rows are padded; defaults to tight rows. */
  stride?: number;
}

export interface LevelOptions {
  /** Long edge of the analysed copy, in pixels. */
  maxEdge?: number;
  /** Largest tilt searched, in degrees. */
  maxAngle?: number;
  /** Below this confidence the frame is reported as having no clear line. */
  minConfidence?: number;
}

export type LevelKind = 'horizontal' | 'vertical';

export interface LevelAngle {
  angle: number;
  confidence: number;
  kind: LevelKind;
}

const RAD = Math.PI / 180;
const DEFAULT_MAX_EDGE = 720;
const DEFAULT_MAX_ANGLE = 20;
const DEFAULT_MIN_CONFIDENCE = 0.35;
/** Grey levels (0..255): below this the frame has nothing to level. */
const MIN_GRADIENT = 2.5;
/** Edges this far below the frame's own strongest edge do not vote. */
const MIN_MAGNITUDE_SHARE = 0.08;
const COARSE_STEP = 0.5;
const COARSE_STRIDE = 4;
const COARSE_BAND = 5;
const FINE_STEP = 0.02;
const FINE_SPAN = 1.5;
const FINE_BAND = 2.5;
const RHO_BIN = 1;
const FINE_RHO_BIN = 0.5;
/** Edge weight on the winning line — as a share of all edge weight — that counts as certainty. */
const SHARE_FOR_CERTAIN = 0.22;
/** A horizon is the usual intent; a vertical has to be measurably the stronger line. */
const HORIZON_BIAS = 1.08;
const LIFT_SIZE = 1024;

/** Fold a line direction into (-45, 45]: the rule `straightenAngle` applies. */
export function quarterDirection(deg: number): number {
  let d = ((deg % 180) + 180) % 180; // [0, 180)
  if (d > 90) d -= 180; // (-90, 90]
  if (d > 45) d -= 90;
  else if (d < -45) d += 90;
  return d;
}

interface Sweep {
  angle: number;
  rho: number;
  mass: number;
}

/**
 * The coarse stage: project the family's edges onto the normal of every
 * candidate tilt and score how sharply they concentrate. A line at the right
 * tilt collapses into one or two rho bins; at any other tilt it smears.
 */
function sweepCoarse(xs: number[], ys: number[], ws: number[], vertical: boolean,
  maxAngle: number, rhoMin: number, rhoCount: number): Sweep | null {
  const bins = Math.round((2 * maxAngle) / COARSE_STEP) + 1;
  const accum = new Float32Array(rhoCount);
  let bestScore = -1;
  let bestBin = 0;
  let bestAccum: Float32Array | null = null;
  for (let b = 0; b < bins; b++) {
    const t = -maxAngle + b * COARSE_STEP;
    const s = Math.sin(t * RAD);
    const c = Math.cos(t * RAD);
    accum.fill(0);
    for (let i = 0; i < xs.length; i += COARSE_STRIDE) {
      const rho = vertical ? xs[i]! * c + ys[i]! * s : ys[i]! * c - xs[i]! * s;
      const k = ((rho - rhoMin) / RHO_BIN) | 0;
      if (k >= 0 && k < rhoCount) accum[k] = accum[k]! + ws[i]!;
    }
    let score = 0;
    for (let k = 0; k < rhoCount; k++) {
      const v = accum[k]!;
      score += v * v;
    }
    if (score > bestScore) {
      bestScore = score;
      bestBin = b;
      bestAccum = Float32Array.from(accum);
    }
  }
  if (!bestAccum) return null;
  let peak = 0;
  for (let k = 1; k < rhoCount; k++) if (bestAccum[k]! > bestAccum[peak]!) peak = k;
  let mass = 0;
  for (let k = Math.max(0, peak - COARSE_BAND); k <= Math.min(rhoCount - 1, peak + COARSE_BAND); k++) mass += bestAccum[k]!;
  if (!(mass > 0)) return null;
  return { angle: -maxAngle + bestBin * COARSE_STEP, rho: rhoMin + (peak + 0.5) * RHO_BIN, mass };
}

/**
 * The straighten angle of the frame's clearest near-horizontal or
 * near-vertical edge, or null when the frame has none worth trusting.
 */
export function detectLevelAngle(image: LevelImage, options: LevelOptions = {}): LevelAngle | null {
  const { width, height, data } = image;
  if (!data || width < 8 || height < 8) return null;
  const format: 'rgba8' | 'rgba16' = image.format === 'rgba16' ? 'rgba16' : 'rgba8';
  const channels = format === 'rgba16' ? 8 : 4;
  const stride = image.stride ?? width * channels;
  if (stride < width * channels || data.length < stride * height) return null;
  const maxEdge = Math.min(2048, Math.max(96, Math.round(options.maxEdge ?? DEFAULT_MAX_EDGE)));
  const maxAngle = Math.min(44, Math.max(1, options.maxAngle ?? DEFAULT_MAX_ANGLE));
  const minConfidence = options.minConfidence ?? DEFAULT_MIN_CONFIDENCE;

  // One sample per step: a 45 MP print costs ~350 k reads, not 45 M.
  const step = Math.max(1, Math.ceil(Math.max(width, height) / maxEdge));
  const gw = Math.floor((width - 1) / step) + 1;
  const gh = Math.floor((height - 1) / step) + 1;
  if (gw < 8 || gh < 8) return null;

  const gray = new Float32Array(gw * gh);
  if (format === 'rgba16') {
    for (let y = 0; y < gh; y++) {
      const ro = y * step * stride;
      for (let x = 0; x < gw; x++) {
        const o = ro + x * step * channels;
        const r = data[o]! | (data[o + 1]! << 8);
        const g = data[o + 2]! | (data[o + 3]! << 8);
        const b = data[o + 4]! | (data[o + 5]! << 8);
        gray[y * gw + x] = (77 * r + 150 * g + 29 * b) / 65536;
      }
    }
  } else {
    for (let y = 0; y < gh; y++) {
      const ro = y * step * stride;
      for (let x = 0; x < gw; x++) {
        const o = ro + x * step * channels;
        gray[y * gw + x] = (77 * data[o]! + 150 * data[o + 1]! + 29 * data[o + 2]!) / 256;
      }
    }
  }

  // 3x3 box blur: a hot pixel (sensor noise, a JPEG artefact) must not outvote
  // the line beside it, and it softens the staircase a stride downsample leaves
  // on a tilted horizon.
  const blurred = new Float32Array(gw * gh);
  for (let y = 0; y < gh; y++) {
    const base = y * gw;
    const up = y > 0 ? base - gw : base;
    const down = y + 1 < gh ? base + gw : base;
    for (let x = 0; x < gw; x++) blurred[base + x] = (gray[up + x]! + gray[base + x]! + gray[down + x]!) / 3;
  }
  const smooth = new Float32Array(gw * gh);
  for (let y = 0; y < gh; y++) {
    const base = y * gw;
    for (let x = 0; x < gw; x++) {
      const l = x > 0 ? blurred[base + x - 1]! : blurred[base]!;
      const c = blurred[base + x]!;
      const r = x + 1 < gw ? blurred[base + x + 1]! : c;
      smooth[base + x] = (l + c + r) / 3;
    }
  }

  const gxArr = new Float32Array(gw * gh);
  const gyArr = new Float32Array(gw * gh);
  const magArr = new Float32Array(gw * gh);
  let maxMag = 0;
  for (let y = 1; y + 1 < gh; y++) {
    for (let x = 1; x + 1 < gw; x++) {
      const i = y * gw + x;
      const tl = smooth[i - gw - 1]!, tc = smooth[i - gw]!, tr = smooth[i - gw + 1]!;
      const ml = smooth[i - 1]!, mr = smooth[i + 1]!;
      const bl = smooth[i + gw - 1]!, bc = smooth[i + gw]!, br = smooth[i + gw + 1]!;
      const gx = tr + 2 * mr + br - tl - 2 * ml - bl;
      const gy = bl + 2 * bc + br - tl - 2 * tc - tr;
      gxArr[i] = gx;
      gyArr[i] = gy;
      const m = Math.sqrt(gx * gx + gy * gy);
      magArr[i] = m;
      if (m > maxMag) maxMag = m;
    }
  }
  if (maxMag < MIN_GRADIENT) return null;

  // Gradient magnitude to a Hough weight, non-linearly: a strong edge is worth
  // more than a weak one but not in proportion, so one blown highlight cannot
  // own the vote.
  const lift = new Float32Array(LIFT_SIZE);
  for (let i = 1; i < LIFT_SIZE; i++) lift[i] = Math.pow(i / (LIFT_SIZE - 1), 1.5);
  const cutoff = Math.max(MIN_GRADIENT, maxMag * MIN_MAGNITUDE_SHARE);
  // Only an edge already within a few degrees of an axis may vote: a 30 deg
  // diagonal is refused here, not at the peak. The cut is a tangent because
  // that is the mismatch the gradient itself carries — no atan2 per pixel.
  const voteCut = Math.tan(((maxAngle + 4) * Math.PI) / 180);
  const hX: number[] = [], hY: number[] = [], hW: number[] = [];
  const vX: number[] = [], vY: number[] = [], vW: number[] = [];
  let totalWeight = 0;
  for (let y = 1; y + 1 < gh; y++) {
    for (let x = 1; x + 1 < gw; x++) {
      const i = y * gw + x;
      const m = magArr[i]!;
      if (m < cutoff) continue;
      const ax = Math.abs(gxArr[i]!);
      const ay = Math.abs(gyArr[i]!);
      const vertical = ax > ay;
      if (vertical ? ay > ax * voteCut : ax > ay * voteCut) continue;
      const w = lift[Math.min(LIFT_SIZE - 1, ((m / maxMag) * (LIFT_SIZE - 1)) | 0)]!;
      if (!(w > 0)) continue;
      totalWeight += w;
      if (vertical) {
        vX.push(x); vY.push(y); vW.push(w);
      } else {
        hX.push(x); hY.push(y); hW.push(w);
      }
    }
  }
  if (hX.length + vX.length < 32) return null;

  const rhoMin = -Math.sqrt(gw * gw + gh * gh) - 2;
  const rhoCount = Math.ceil((-2 * rhoMin) / RHO_BIN) + 1;
  const coarseH = hX.length ? sweepCoarse(hX, hY, hW, false, maxAngle, rhoMin, rhoCount) : null;
  const coarseV = vX.length ? sweepCoarse(vX, vY, vW, true, maxAngle, rhoMin, rhoCount) : null;
  if (!coarseH && !coarseV) return null;
  const useHorizontal = !!coarseH && (!coarseV || coarseH.mass * HORIZON_BIAS >= coarseV.mass);
  const kind: LevelKind = useHorizontal ? 'horizontal' : 'vertical';
  const vertical = !useHorizontal;
  const coarse = (useHorizontal ? coarseH : coarseV)!;
  const xs = useHorizontal ? hX : vX;
  const ys = useHorizontal ? hY : vY;
  const ws = useHorizontal ? hW : vW;

  // The winning line, at the coarse angle: the pixels within a few pixels of
  // the peak rho. The fine sweep only has to look at those.
  const ca = coarse.angle * RAD;
  const cs = Math.sin(ca);
  const cc = Math.cos(ca);
  const lineX: number[] = [], lineY: number[] = [], lineW: number[] = [];
  for (let i = 0; i < xs.length; i++) {
    const rho = vertical ? xs[i]! * cc + ys[i]! * cs : ys[i]! * cc - xs[i]! * cs;
    if (Math.abs(rho - coarse.rho) <= COARSE_BAND + 1) {
      lineX.push(xs[i]!); lineY.push(ys[i]!); lineW.push(ws[i]!);
    }
  }
  if (lineX.length < 16) return null;

  const fineBins = Math.round((2 * FINE_SPAN) / FINE_STEP) + 1;
  const fineRhoMin = coarse.rho - 12;
  const fineRhoCount = Math.ceil(24 / FINE_RHO_BIN) + 1;
  const fineAccum = new Float32Array(fineRhoCount);
  const scores = new Float32Array(fineBins);
  let bestBin = 0;
  let bestScore = -1;
  for (let b = 0; b < fineBins; b++) {
    const t = coarse.angle - FINE_SPAN + b * FINE_STEP;
    const s = Math.sin(t * RAD);
    const c = Math.cos(t * RAD);
    fineAccum.fill(0);
    for (let i = 0; i < lineX.length; i++) {
      const rho = vertical ? lineX[i]! * c + lineY[i]! * s : lineY[i]! * c - lineX[i]! * s;
      const k = ((rho - fineRhoMin) / FINE_RHO_BIN) | 0;
      if (k >= 0 && k < fineRhoCount) fineAccum[k] = fineAccum[k]! + lineW[i]!;
    }
    let score = 0;
    for (let k = 0; k < fineRhoCount; k++) {
      const v = fineAccum[k]!;
      score += v * v;
    }
    scores[b] = score;
    if (score > bestScore) {
      bestScore = score;
      bestBin = b;
    }
  }
  // Parabolic fit through the peak bin and its neighbours: the answer is
  // finer than the 0.02 deg grid without a second sweep.
  const s0 = scores[Math.max(0, bestBin - 1)]!;
  const s1 = scores[bestBin]!;
  const s2 = scores[Math.min(fineBins - 1, bestBin + 1)]!;
  const denom = s0 - 2 * s1 + s2;
  const offset = denom !== 0 ? Math.max(-1, Math.min(1, (0.5 * (s0 - s2)) / denom)) : 0;
  // The same fold straightenAngle applies, so the caller can pass this angle
  // straight to straightened().
  const angle = quarterDirection(coarse.angle - FINE_SPAN + (bestBin + offset) * FINE_STEP);
  if (!(Math.abs(angle) <= maxAngle + 0.5)) return null;

  // How much of the frame's edge weight lies on this line.
  const fa = angle * RAD;
  const fs = Math.sin(fa);
  const fc = Math.cos(fa);
  const finalRhoMin = coarse.rho - 12;
  const finalAccum = new Float32Array(fineRhoCount);
  for (let i = 0; i < lineX.length; i++) {
    const rho = vertical ? lineX[i]! * fc + lineY[i]! * fs : lineY[i]! * fc - lineX[i]! * fs;
    const k = ((rho - finalRhoMin) / FINE_RHO_BIN) | 0;
    if (k >= 0 && k < fineRhoCount) finalAccum[k] = finalAccum[k]! + lineW[i]!;
  }
  let peak = 0;
  for (let k = 1; k < fineRhoCount; k++) if (finalAccum[k]! > finalAccum[peak]!) peak = k;
  const lineRho = finalRhoMin + (peak + 0.5) * FINE_RHO_BIN;
  let lineMass = 0;
  let lineCount = 0;
  for (let i = 0; i < lineX.length; i++) {
    const rho = vertical ? lineX[i]! * fc + lineY[i]! * fs : lineY[i]! * fc - lineX[i]! * fs;
    if (Math.abs(rho - lineRho) <= FINE_BAND) {
      lineMass += lineW[i]!;
      lineCount += 1;
    }
  }
  const share = totalWeight > 0 ? lineMass / totalWeight : 0;
  const support = Math.min(1, lineCount / Math.max(24, 0.0015 * gw * gh));
  const confidence = Math.min(1, share / SHARE_FOR_CERTAIN) * support;
  if (!(confidence >= minConfidence)) return null;
  return { angle: angle === 0 ? 0 : angle, confidence, kind };
}
