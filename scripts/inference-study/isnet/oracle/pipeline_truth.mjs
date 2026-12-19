// Independent mathematical reference for ClearRoll's ISNet subject segmentation pipeline.
// Derived directly from production sources:
//   - engine/host/segmentation_model.cpp (srgb, to_square_input, normalize_probability)
//   - engine/host/subject_mask.cpp (ellipse_mask, morph3x3, chamfer, mask_from_probability)
// Pure JavaScript (Node built-ins only), zero candidate code reuse.

export const MODEL_EDGE = 1024;
export const WORKING_LONG_EDGE = 384;
export const EXPECTED_RAW_DIMS = Object.freeze([1, 1, MODEL_EDGE, MODEL_EDGE]);

export const MIN_AREA_FRACTION_OPEN = 0.02;
export const MODEL_MIN_AREA_FRACTION = 0.001;
export const MODEL_MIN_AREA_PIXELS = 16;
export const MODEL_MAX_AREA_FRACTION = 0.95;
export const MODEL_SECONDARY_COMPONENT_FRACTION = 0.15;
export const FALLBACK_HALF_WIDTH = 0.30;
export const FALLBACK_HALF_HEIGHT = 0.38;
export const DISTANCE_INF = Math.fround(1.0e20);

export const THRESHOLDS = Object.freeze({
  maxAbsProb: 1e-5,
  probThresholdFlips: 0,
  maskThresholdFlips: 0,
  maxAbsSdf: 0.002,
  oracleInternalSdfTol: 1e-5,
  minRawSpan: 1e-6,
  minDistinctProbMaxAbs: 0.05,
  minDistinctSdfMaxAbs: 0.01,
  ellipseMatchEps: 1e-4,
});

function llroundNonNeg(x) {
  return Math.floor(x + 0.5);
}

export function srgbEncode(linear) {
  const x = Math.fround(linear);
  if (!(x > 0)) return 0;
  if (x >= 1) return 1;
  const cutoff = Math.fround(0.0031308);
  if (x <= cutoff) return Math.fround(Math.fround(12.92) * x);
  const invGamma = Math.fround(1.0 / Math.fround(2.4));
  return Math.fround(
    Math.fround(1.055) * Math.fround(Math.pow(x, invGamma)) - Math.fround(0.055),
  );
}

export function preprocessToSquareInput(rgbHwc, width, height, options = {}) {
  const edge = options.edge ?? MODEL_EDGE;
  const encodedSrgb = options.encodedSrgb ?? false;
  const mean = options.mean ?? [0.5, 0.5, 0.5];
  const invStd = options.invStd ?? [1.0, 1.0, 1.0];

  if (!(rgbHwc instanceof Float32Array)) {
    throw new Error('rgbHwc must be a Float32Array');
  }
  if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0) {
    throw new Error('invalid image dimensions');
  }
  if (!Number.isInteger(edge) || edge < 64) {
    throw new Error('invalid model edge');
  }
  if (rgbHwc.length !== width * height * 3) {
    throw new Error(`rgbHwc length ${rgbHwc.length} != ${width * height * 3}`);
  }
  for (let i = 0; i < rgbHwc.length; i += 1) {
    if (!Number.isFinite(rgbHwc[i])) {
      throw new Error(`non-finite input RGB value at index ${i}`);
    }
  }

  const area = edge * edge;
  const out = new Float32Array(area * 3);
  const sx = width / edge;
  const sy = height / edge;
  const m0 = Math.fround(mean[0]);
  const m1 = Math.fround(mean[1]);
  const m2 = Math.fround(mean[2]);
  const s0 = Math.fround(invStd[0]);
  const s1 = Math.fround(invStd[1]);
  const s2 = Math.fround(invStd[2]);

  for (let y = 0; y < edge; y += 1) {
    const fy = (y + 0.5) * sy - 0.5;
    let y0 = Math.floor(fy);
    let wy = fy - y0;
    if (y0 < 0) {
      y0 = 0;
      wy = 0.0;
    }
    const y1 = Math.min(height - 1, y0 + 1);
    for (let x = 0; x < edge; x += 1) {
      const fx = (x + 0.5) * sx - 0.5;
      let x0 = Math.floor(fx);
      let wx = fx - x0;
      if (x0 < 0) {
        x0 = 0;
        wx = 0.0;
      }
      const x1 = Math.min(width - 1, x0 + 1);
      const i00 = (y0 * width + x0) * 3;
      const i10 = (y0 * width + x1) * 3;
      const i01 = (y1 * width + x0) * 3;
      const i11 = (y1 * width + x1) * 3;
      const at = y * edge + x;
      for (let c = 0; c < 3; c += 1) {
        const top = rgbHwc[i00 + c] * (1.0 - wx) + rgbHwc[i10 + c] * wx;
        const bottom = rgbHwc[i01 + c] * (1.0 - wx) + rgbHwc[i11 + c] * wx;
        const linear = Math.fround(top * (1.0 - wy) + bottom * wy);
        const ch = encodedSrgb
          ? Math.fround(Math.min(1, Math.max(0, linear)))
          : srgbEncode(linear);
        const mc = c === 0 ? m0 : c === 1 ? m1 : m2;
        const sc = c === 0 ? s0 : c === 1 ? s1 : s2;
        out[c * area + at] = Math.fround(Math.fround(ch - mc) * sc);
      }
    }
  }
  return out;
}

export function normalizeProbability(raw, options = {}) {
  const edge = options.edge ?? MODEL_EDGE;
  const useSigmoid = options.useSigmoid ?? false;
  const dims = options.dims ?? null;
  const expected = edge * edge;

  if (!(raw instanceof Float32Array)) {
    throw new Error('raw output must be a Float32Array');
  }
  if (dims !== null) {
    const ok =
      Array.isArray(dims) &&
      dims.length === 4 &&
      dims[0] === 1 &&
      dims[1] === 1 &&
      dims[2] === edge &&
      dims[3] === edge;
    if (!ok) {
      throw new Error(`unexpected raw tensor shape: ${JSON.stringify(dims)}`);
    }
  }
  if (raw.length !== expected) {
    throw new Error(`unexpected raw tensor length: ${raw.length} != ${expected}`);
  }

  let low = raw[0];
  let high = raw[0];
  for (let i = 0; i < expected; i += 1) {
    const v = raw[i];
    if (!Number.isFinite(v)) {
      throw new Error(`non-finite raw output at index ${i}`);
    }
    if (v < low) low = v;
    if (v > high) high = v;
  }

  const probability = new Float32Array(expected);
  if (useSigmoid) {
    const isLogits = low < Math.fround(-0.05) || high > Math.fround(1.05);
    if (isLogits) {
      for (let i = 0; i < expected; i += 1) {
        const clamped = Math.fround(Math.min(40, Math.max(-40, raw[i])));
        probability[i] = Math.fround(1.0 / Math.fround(1.0 + Math.fround(Math.exp(-clamped))));
      }
    } else {
      for (let i = 0; i < expected; i += 1) {
        probability[i] = Math.fround(Math.min(1, Math.max(0, raw[i])));
      }
    }
    return { probability, rawMin: low, rawMax: high, rawSpan: Math.fround(high - low), degenerate: false };
  }

  const span = Math.fround(high - low);
  const eps = Math.fround(THRESHOLDS.minRawSpan);
  if (span > eps) {
    const inv = Math.fround(1.0 / span);
    for (let i = 0; i < expected; i += 1) {
      const scaled = Math.fround(Math.fround(raw[i] - low) * inv);
      probability[i] = scaled < 0 ? 0 : scaled > 1 ? 1 : scaled;
    }
    return { probability, rawMin: low, rawMax: high, rawSpan: span, degenerate: false };
  }
  probability.fill(0);
  return { probability, rawMin: low, rawMax: high, rawSpan: span, degenerate: true };
}

export function ellipseMaskSdf(mw, mh) {
  const n = mw * mh;
  const sdf = new Float32Array(n);
  if (mw === 0 || mh === 0) return sdf;
  const ax = FALLBACK_HALF_WIDTH * mw;
  const ay = FALLBACK_HALF_HEIGHT * mh;
  const minAxis = Math.min(ax, ay);
  const normalise = 1.0 / Math.min(mw, mh);
  for (let y = 0; y < mh; y += 1) {
    const ny = (y + 0.5) / mh;
    const qy = ((ny - 0.5) * mh) / ay;
    for (let x = 0; x < mw; x += 1) {
      const nx = (x + 0.5) / mw;
      const qx = ((nx - 0.5) * mw) / ax;
      const r = Math.sqrt(qx * qx + qy * qy);
      sdf[y * mw + x] = Math.fround((1.0 - r) * minAxis * normalise);
    }
  }
  return sdf;
}

function morph3x3(src, dst, w, h, dilate) {
  for (let y = 0; y < h; y += 1) {
    const ym1 = y > 0 ? y - 1 : 0;
    const yp1 = y + 1 < h ? y + 1 : h - 1;
    const rowM = ym1 * w;
    const row0 = y * w;
    const rowP = yp1 * w;
    for (let x = 0; x < w; x += 1) {
      const xm1 = x > 0 ? x - 1 : 0;
      const xp1 = x + 1 < w ? x + 1 : w - 1;
      if (dilate) {
        dst[row0 + x] =
          src[rowM + xm1] |
          src[rowM + x] |
          src[rowM + xp1] |
          src[row0 + xm1] |
          src[row0 + x] |
          src[row0 + xp1] |
          src[rowP + xm1] |
          src[rowP + x] |
          src[rowP + xp1];
      } else {
        dst[row0 + x] =
          src[rowM + xm1] &
          src[rowM + x] &
          src[rowM + xp1] &
          src[row0 + xm1] &
          src[row0 + x] &
          src[row0 + xp1] &
          src[rowP + xm1] &
          src[rowP + x] &
          src[rowP + xp1];
      }
    }
  }
}

export function chamferDistance(dist, w, h) {
  const kOrth = 3.0;
  const kDiag = 4.0;
  for (let y = 0; y < h; y += 1) {
    const row = y * w;
    for (let x = 0; x < w; x += 1) {
      const i = row + x;
      let d = dist[i];
      if (x > 0) {
        const c = Math.fround(dist[i - 1] + kOrth);
        if (c < d) d = c;
      }
      if (y > 0) {
        const up = i - w;
        const cU = Math.fround(dist[up] + kOrth);
        if (cU < d) d = cU;
        if (x > 0) {
          const cUL = Math.fround(dist[up - 1] + kDiag);
          if (cUL < d) d = cUL;
        }
        if (x + 1 < w) {
          const cUR = Math.fround(dist[up + 1] + kDiag);
          if (cUR < d) d = cUR;
        }
      }
      dist[i] = d;
    }
  }
  for (let y = h - 1; y >= 0; y -= 1) {
    const row = y * w;
    for (let x = w - 1; x >= 0; x -= 1) {
      const i = row + x;
      let d = dist[i];
      if (x + 1 < w) {
        const c = Math.fround(dist[i + 1] + kOrth);
        if (c < d) d = c;
      }
      if (y + 1 < h) {
        const dn = i + w;
        const cD = Math.fround(dist[dn] + kOrth);
        if (cD < d) d = cD;
        if (x > 0) {
          const cDL = Math.fround(dist[dn - 1] + kDiag);
          if (cDL < d) d = cDL;
        }
        if (x + 1 < w) {
          const cDR = Math.fround(dist[dn + 1] + kDiag);
          if (cDR < d) d = cDR;
        }
      }
      dist[i] = d;
    }
  }
  for (let i = 0; i < dist.length; i += 1) {
    dist[i] = Math.fround(dist[i] / 3.0);
  }
}

export function maskFromProbability(probability, pw, ph, mw = WORKING_LONG_EDGE, mh = WORKING_LONG_EDGE) {
  if (!(probability instanceof Float32Array)) {
    throw new Error('probability must be a Float32Array');
  }
  const n = mw * mh;
  if (pw === 0 || ph === 0 || probability.length < pw * ph || mw < 8 || mh < 8) {
    return {
      w: mw,
      h: mh,
      score: new Float32Array(n),
      smooth: new Float32Array(n),
      smoothedThresholdMask: new Uint8Array(n),
      cleanedMask: new Uint8Array(n),
      rawArea: 0,
      opened: false,
      area: 0,
      areaFraction: 0,
      componentCount: 0,
      keptComponentCount: 0,
      ellipseSubstituted: true,
      ellipseReason: 'invalid_dimensions',
      sdf: ellipseMaskSdf(mw, mh),
    };
  }

  // 1. Bilinear resample from pw x ph to mw x mh.
  const score = new Float32Array(n);
  for (let y = 0; y < mh; y += 1) {
    const fy = ((y + 0.5) * ph) / mh - 0.5;
    const y0 = Math.max(0, Math.min(ph - 1, Math.floor(fy)));
    const y1 = Math.min(ph - 1, y0 + 1);
    const wy = Math.max(0.0, Math.min(1.0, fy - y0));
    const row0 = y0 * pw;
    const row1 = y1 * pw;
    const outRow = y * mw;
    for (let x = 0; x < mw; x += 1) {
      const fx = ((x + 0.5) * pw) / mw - 0.5;
      const x0 = Math.max(0, Math.min(pw - 1, Math.floor(fx)));
      const x1 = Math.min(pw - 1, x0 + 1);
      const wx = Math.max(0.0, Math.min(1.0, fx - x0));
      const top = probability[row0 + x0] * (1.0 - wx) + probability[row0 + x1] * wx;
      const bottom = probability[row1 + x0] * (1.0 - wx) + probability[row1 + x1] * wx;
      score[outRow + x] = Math.fround(top * (1.0 - wy) + bottom * wy);
    }
  }

  // 2. 3x3 box smooth with clamped borders.
  const smooth = new Float32Array(n);
  for (let y = 0; y < mh; y += 1) {
    const ym1 = y > 0 ? y - 1 : 0;
    const yp1 = y + 1 < mh ? y + 1 : mh - 1;
    const rM = ym1 * mw;
    const r0 = y * mw;
    const rP = yp1 * mw;
    for (let x = 0; x < mw; x += 1) {
      const xm1 = x > 0 ? x - 1 : 0;
      const xp1 = x + 1 < mw ? x + 1 : mw - 1;
      const sum =
        score[rM + xm1] +
        score[rM + x] +
        score[rM + xp1] +
        score[r0 + xm1] +
        score[r0 + x] +
        score[r0 + xp1] +
        score[rP + xm1] +
        score[rP + x] +
        score[rP + xp1];
      smooth[r0 + x] = Math.fround(sum / 9.0);
    }
  }

  // 3. Smoothed threshold mask (>= 0.5f).
  const smoothedThresholdMask = new Uint8Array(n);
  let rawArea = 0;
  for (let i = 0; i < n; i += 1) {
    const on = smooth[i] >= 0.5 ? 1 : 0;
    smoothedThresholdMask[i] = on;
    rawArea += on;
  }

  // 4. 3x3 morphological open (only if rawArea >= 2% of frame) and close.
  const mask = new Uint8Array(smoothedThresholdMask);
  const tmp = new Uint8Array(n);
  const opened = rawArea >= MIN_AREA_FRACTION_OPEN * n;
  if (opened) {
    morph3x3(mask, tmp, mw, mh, false);
    morph3x3(tmp, mask, mw, mh, true);
  }
  morph3x3(mask, tmp, mw, mh, true);
  morph3x3(tmp, mask, mw, mh, false);

  // 5. 8-connected components; retain primary + >= max(16, llround(0.15 * largest)).
  const labels = new Int32Array(n);
  labels.fill(-1);
  const compAreas = [];
  const stack = new Uint32Array(n);
  let largest = -1;
  let largestArea = 0;
  let nextLabel = 0;

  for (let start = 0; start < n; start += 1) {
    if (!mask[start] || labels[start] >= 0) continue;
    let area = 0;
    let sp = 0;
    labels[start] = nextLabel;
    stack[sp++] = start;
    while (sp > 0) {
      const p = stack[--sp];
      area += 1;
      const px = p % mw;
      const py = (p - px) / mw;
      for (let dy = -1; dy <= 1; dy += 1) {
        const qy = py + dy;
        if (qy < 0 || qy >= mh) continue;
        for (let dx = -1; dx <= 1; dx += 1) {
          if (dx === 0 && dy === 0) continue;
          const qx = px + dx;
          if (qx < 0 || qx >= mw) continue;
          const q = qy * mw + qx;
          if (mask[q] && labels[q] < 0) {
            labels[q] = nextLabel;
            stack[sp++] = q;
          }
        }
      }
    }
    compAreas.push(area);
    if (area > largestArea) {
      largestArea = area;
      largest = nextLabel;
    }
    nextLabel += 1;
  }

  if (largest < 0) {
    return {
      w: mw,
      h: mh,
      score,
      smooth,
      smoothedThresholdMask,
      cleanedMask: new Uint8Array(n),
      rawArea,
      opened,
      area: 0,
      areaFraction: 0,
      componentCount: 0,
      keptComponentCount: 0,
      ellipseSubstituted: true,
      ellipseReason: 'empty_after_cleanup',
      sdf: ellipseMaskSdf(mw, mh),
    };
  }

  const minKeepArea = Math.max(
    MODEL_MIN_AREA_PIXELS,
    llroundNonNeg(largestArea * MODEL_SECONDARY_COMPONENT_FRACTION),
  );
  let keptComponentCount = 0;
  const keepLabel = new Uint8Array(compAreas.length);
  for (let lbl = 0; lbl < compAreas.length; lbl += 1) {
    if (lbl === largest || compAreas[lbl] >= minKeepArea) {
      keepLabel[lbl] = 1;
      keptComponentCount += 1;
    }
  }
  for (let i = 0; i < n; i += 1) {
    const lbl = labels[i];
    mask[i] = lbl >= 0 && keepLabel[lbl] ? 1 : 0;
  }

  // 6. 4-connected hole fill from frame borders.
  const outside = new Uint8Array(n);
  let sp = 0;
  for (let x = 0; x < mw; x += 1) {
    const top = x;
    const bot = (mh - 1) * mw + x;
    if (!mask[top] && !outside[top]) {
      outside[top] = 1;
      stack[sp++] = top;
    }
    if (!mask[bot] && !outside[bot]) {
      outside[bot] = 1;
      stack[sp++] = bot;
    }
  }
  for (let y = 0; y < mh; y += 1) {
    const left = y * mw;
    const right = left + (mw - 1);
    if (!mask[left] && !outside[left]) {
      outside[left] = 1;
      stack[sp++] = left;
    }
    if (!mask[right] && !outside[right]) {
      outside[right] = 1;
      stack[sp++] = right;
    }
  }
  while (sp > 0) {
    const p = stack[--sp];
    const px = p % mw;
    const py = (p - px) / mw;
    if (px > 0) {
      const q = p - 1;
      if (!mask[q] && !outside[q]) {
        outside[q] = 1;
        stack[sp++] = q;
      }
    }
    if (px + 1 < mw) {
      const q = p + 1;
      if (!mask[q] && !outside[q]) {
        outside[q] = 1;
        stack[sp++] = q;
      }
    }
    if (py > 0) {
      const q = p - mw;
      if (!mask[q] && !outside[q]) {
        outside[q] = 1;
        stack[sp++] = q;
      }
    }
    if (py + 1 < mh) {
      const q = p + mw;
      if (!mask[q] && !outside[q]) {
        outside[q] = 1;
        stack[sp++] = q;
      }
    }
  }

  let area = 0;
  for (let i = 0; i < n; i += 1) {
    if (!mask[i] && !outside[i]) mask[i] = 1;
    area += mask[i];
  }
  const areaFraction = area / n;

  if (
    area < MODEL_MIN_AREA_PIXELS ||
    areaFraction < MODEL_MIN_AREA_FRACTION ||
    areaFraction > MODEL_MAX_AREA_FRACTION
  ) {
    return {
      w: mw,
      h: mh,
      score,
      smooth,
      smoothedThresholdMask,
      cleanedMask: mask,
      rawArea,
      opened,
      area,
      areaFraction,
      componentCount: compAreas.length,
      keptComponentCount,
      ellipseSubstituted: true,
      ellipseReason: 'area_out_of_bounds',
      sdf: ellipseMaskSdf(mw, mh),
    };
  }

  // 7. 3-4 Chamfer SDF normalised by 1 / min(mw, mh).
  const toBackground = new Float32Array(n);
  const toForeground = new Float32Array(n);
  toBackground.fill(DISTANCE_INF);
  toForeground.fill(DISTANCE_INF);
  for (let i = 0; i < n; i += 1) {
    if (mask[i]) toForeground[i] = 0;
    else toBackground[i] = 0;
  }
  chamferDistance(toBackground, mw, mh);
  chamferDistance(toForeground, mw, mh);

  const sdf = new Float32Array(n);
  const normalise = 1.0 / Math.min(mw, mh);
  for (let i = 0; i < n; i += 1) {
    const d = mask[i] ? toBackground[i] : -toForeground[i];
    if (!Number.isFinite(d)) {
      return {
        w: mw,
        h: mh,
        score,
        smooth,
        smoothedThresholdMask,
        cleanedMask: mask,
        rawArea,
        opened,
        area,
        areaFraction,
        componentCount: compAreas.length,
        keptComponentCount,
        ellipseSubstituted: true,
        ellipseReason: 'nonfinite_chamfer',
        sdf: ellipseMaskSdf(mw, mh),
      };
    }
    sdf[i] = Math.fround(d * normalise);
  }

  return {
    w: mw,
    h: mh,
    score,
    smooth,
    smoothedThresholdMask,
    cleanedMask: mask,
    rawArea,
    opened,
    area,
    areaFraction,
    componentCount: compAreas.length,
    keptComponentCount,
    ellipseSubstituted: false,
    ellipseReason: null,
    sdf,
  };
}

export function inspectProbability(prob, expectedLen = MODEL_EDGE * MODEL_EDGE) {
  if (!(prob instanceof Float32Array)) {
    return { ok: false, reason: 'probability is not Float32Array' };
  }
  if (prob.length !== expectedLen) {
    return { ok: false, reason: `probability length ${prob.length} != ${expectedLen}` };
  }
  let min = Infinity;
  let max = -Infinity;
  let fgCount = 0;
  for (let i = 0; i < prob.length; i += 1) {
    const v = prob[i];
    if (!Number.isFinite(v)) {
      return { ok: false, reason: `non-finite probability at index ${i}` };
    }
    if (v < 0 || v > 1) {
      return { ok: false, reason: `probability out of [0,1] at index ${i}: ${v}` };
    }
    if (v < min) min = v;
    if (v > max) max = v;
    if (v >= 0.5) fgCount += 1;
  }
  const span = max - min;
  if (!(span > THRESHOLDS.minRawSpan)) {
    return { ok: false, reason: `constant/degenerate probability (span=${span})` };
  }
  if (fgCount === 0 || fgCount === prob.length) {
    return { ok: false, reason: `degenerate probability threshold split (fg=${fgCount}/${prob.length})` };
  }
  return { ok: true, min, max, span, fgCount, count: prob.length };
}

export function inspectMask(mask, expectedLen = WORKING_LONG_EDGE * WORKING_LONG_EDGE) {
  if (!(mask instanceof Uint8Array)) {
    return { ok: false, reason: 'mask is not Uint8Array' };
  }
  if (mask.length !== expectedLen) {
    return { ok: false, reason: `mask length ${mask.length} != ${expectedLen}` };
  }
  let fgCount = 0;
  for (let i = 0; i < mask.length; i += 1) {
    const v = mask[i];
    if (v !== 0 && v !== 1) {
      return { ok: false, reason: `mask byte out of {0,1} at index ${i}: ${v}` };
    }
    fgCount += v;
  }
  if (fgCount === 0 || fgCount === mask.length) {
    return { ok: false, reason: `degenerate binary mask (fg=${fgCount}/${mask.length})` };
  }
  return { ok: true, fgCount, count: mask.length };
}

export function inspectSdf(sdf, expectedLen = WORKING_LONG_EDGE * WORKING_LONG_EDGE, ellipseRef = null) {
  if (!(sdf instanceof Float32Array)) {
    return { ok: false, reason: 'sdf is not Float32Array' };
  }
  if (sdf.length !== expectedLen) {
    return { ok: false, reason: `sdf length ${sdf.length} != ${expectedLen}` };
  }
  let min = Infinity;
  let max = -Infinity;
  let posCount = 0;
  let negCount = 0;
  for (let i = 0; i < sdf.length; i += 1) {
    const v = sdf[i];
    if (!Number.isFinite(v)) {
      return { ok: false, reason: `non-finite sdf at index ${i}` };
    }
    if (v < min) min = v;
    if (v > max) max = v;
    if (v > 0) posCount += 1;
    else if (v < 0) negCount += 1;
  }
  if (posCount === 0 || negCount === 0) {
    return { ok: false, reason: `sdf missing both signs (pos=${posCount}, neg=${negCount})` };
  }
  let ellipseMaxAbs = null;
  let matchesEllipse = false;
  if (ellipseRef) {
    if (ellipseRef.length !== sdf.length) {
      return { ok: false, reason: 'ellipse reference length mismatch' };
    }
    let m = 0;
    for (let i = 0; i < sdf.length; i += 1) {
      const d = Math.abs(sdf[i] - ellipseRef[i]);
      if (d > m) m = d;
    }
    ellipseMaxAbs = m;
    matchesEllipse = m <= THRESHOLDS.ellipseMatchEps;
  }
  return { ok: true, min, max, posCount, negCount, ellipseMaxAbs, matchesEllipse, count: sdf.length };
}

export function compareFloatArrays(a, b) {
  if (!(a instanceof Float32Array) || !(b instanceof Float32Array)) {
    throw new Error('compareFloatArrays requires Float32Array inputs');
  }
  if (a.length !== b.length) {
    throw new Error(`length mismatch: ${a.length} != ${b.length}`);
  }
  let maxAbs = 0;
  let changed = 0;
  let exactBitwise = true;
  let thresholdFlips = 0;
  const viewA = new Uint32Array(a.buffer, a.byteOffset, a.length);
  const viewB = new Uint32Array(b.buffer, b.byteOffset, b.length);
  for (let i = 0; i < a.length; i += 1) {
    const x = a[i];
    const y = b[i];
    if (!Number.isFinite(x) || !Number.isFinite(y)) {
      throw new Error(`non-finite value at index ${i}`);
    }
    if (viewA[i] !== viewB[i]) {
      exactBitwise = false;
    }
    if (!Object.is(x, y)) changed += 1;
    const d = Math.abs(x - y);
    if (d > maxAbs) maxAbs = d;
    if ((x >= 0.5) !== (y >= 0.5)) thresholdFlips += 1;
  }
  return { count: a.length, maxAbs, changed, exactBitwise, thresholdFlips };
}

export function compareByteMasks(a, b) {
  if (!(a instanceof Uint8Array) || !(b instanceof Uint8Array)) {
    throw new Error('compareByteMasks requires Uint8Array inputs');
  }
  if (a.length !== b.length) {
    throw new Error(`mask length mismatch: ${a.length} != ${b.length}`);
  }
  let flips = 0;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] !== b[i]) flips += 1;
  }
  return { count: a.length, flips, exact: flips === 0 };
}

// Deterministic synthetic probability maps for lightweight oracle self-testing.
// Produces distinct, high-margin, non-degenerate salient silhouettes (never near 0.5 plateaus).
export function makeSyntheticProbability(variant, edge = MODEL_EDGE) {
  const prob = new Float32Array(edge * edge);
  for (let y = 0; y < edge; y += 1) {
    const ny = (y + 0.5) / edge;
    for (let x = 0; x < edge; x += 1) {
      const nx = (x + 0.5) / edge;
      let dist;
      if (variant === 0) {
        // Off-centre vertical capsule/portrait silhouette (distinct from centred ellipse).
        const dx = (nx - 0.36) / 0.16;
        const dy = (ny - 0.52) / 0.28;
        dist = Math.sqrt(dx * dx + dy * dy) - 1.0;
      } else {
        // Two-subject silhouette on right + upper-left (clearly distinct from variant 0).
        const dx1 = (nx - 0.67) / 0.14;
        const dy1 = (ny - 0.48) / 0.22;
        const d1 = Math.sqrt(dx1 * dx1 + dy1 * dy1) - 1.0;
        const dx2 = (nx - 0.28) / 0.09;
        const dy2 = (ny - 0.32) / 0.14;
        const d2 = Math.sqrt(dx2 * dx2 + dy2 * dy2) - 1.0;
        dist = Math.min(d1, d2);
      }
      // Steep smooth transition avoiding flat 0.5 plateaus; exact range [0, 1].
      const raw = 1.0 / (1.0 + Math.exp(dist * 18.0));
      prob[y * edge + x] = Math.fround(raw);
    }
  }
  // Exact minmax to match ISNet's normalize_probability output range [0, 1].
  return normalizeProbability(prob, { edge, useSigmoid: false }).probability;
}
