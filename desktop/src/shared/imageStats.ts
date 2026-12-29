// imageStats.ts — pure pixel analytics & A/B diff helpers for testBridge & Agent tools.
// Zero React, DOM, Tauri, or Node imports so shared/ stays clean under arch-check --strict.

export interface NormalizedRoi {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface PixelBufferLike {
  width: number;
  height: number;
  data: Uint8Array;
  format?: 'rgba8' | 'rgba16';
  rowBytes?: number;
}

export interface LumaPercentiles {
  p01: number;
  p05: number;
  p25: number;
  p50: number;
  p75: number;
  p95: number;
  p99: number;
}

export interface ImageAnalytics {
  width: number;
  height: number;
  format: 'rgba8' | 'rgba16';
  sampleCount: number;
  nonZeroPixels: number;
  meanRgb: [number, number, number];
  stdDevRgb: [number, number, number];
  meanLuma: number;
  minLuma: number;
  maxLuma: number;
  stdDevLuma: number;
  clippedLowFraction: number;
  clippedHighFraction: number;
  clippedLowRgb: [number, number, number];
  clippedHighRgb: [number, number, number];
  meanChannelSpread: number;
  maxChannelSpread: number;
  lumaPercentiles: LumaPercentiles;
  checksum: number;
  roi?: NormalizedRoi;
}

export interface ImageDiffMetrics {
  width: number;
  height: number;
  baselineWidth: number | null;
  baselineHeight: number | null;
  candidateWidth: number | null;
  candidateHeight: number | null;
  sameDimensions: boolean;
  comparable: boolean;
  reason: string;
  sampleCount: number;
  meanAbsDiffRgb: [number, number, number] | null;
  maxAbsDiffRgb: [number, number, number] | null;
  meanLumaDelta: number | null;
  changedPixelFraction: number | null;
}

const clamp01 = (v: number): number => (v < 0 ? 0 : v > 1 ? 1 : v);

function normalizeRoi(roi: NormalizedRoi): NormalizedRoi {
  const x = clamp01(Number.isFinite(roi.x) ? roi.x : 0);
  const y = clamp01(Number.isFinite(roi.y) ? roi.y : 0);
  const w = clamp01(Number.isFinite(roi.width) ? roi.width : 1 - x);
  const h = clamp01(Number.isFinite(roi.height) ? roi.height : 1 - y);
  return {
    x,
    y,
    width: Math.min(w, Math.max(0, 1 - x)),
    height: Math.min(h, Math.max(0, 1 - y)),
  };
}

function roiBounds(width: number, height: number, roi?: NormalizedRoi): {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  normalized?: NormalizedRoi;
} {
  if (!roi) return { x0: 0, y0: 0, x1: width, y1: height };
  const n = normalizeRoi(roi);
  const x0 = Math.max(0, Math.min(width - 1, Math.floor(n.x * width)));
  const y0 = Math.max(0, Math.min(height - 1, Math.floor(n.y * height)));
  const x1 = Math.max(x0 + 1, Math.min(width, Math.ceil((n.x + n.width) * width)));
  const y1 = Math.max(y0 + 1, Math.min(height, Math.ceil((n.y + n.height) * height)));
  return { x0, y0, x1, y1, normalized: n };
}

function pixelReader(buf: PixelBufferLike): {
  format: 'rgba8' | 'rgba16';
  rowBytes: number;
  readRgb: (x: number, y: number) => [number, number, number] | null;
} {
  const format = buf.format ?? 'rgba8';
  const is16 = format === 'rgba16';
  const defaultRowBytes = buf.width * (is16 ? 8 : 4);
  const rowBytes = buf.rowBytes && buf.rowBytes >= defaultRowBytes ? buf.rowBytes : defaultRowBytes;
  const data = buf.data;
  if (is16) {
    const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
    const scale = 1 / 65535;
    return {
      format,
      rowBytes,
      readRgb(x: number, y: number): [number, number, number] | null {
        const off = y * rowBytes + x * 8;
        if (off + 6 > data.byteLength) return null;
        return [
          view.getUint16(off, true) * scale,
          view.getUint16(off + 2, true) * scale,
          view.getUint16(off + 4, true) * scale,
        ];
      },
    };
  }
  const scale = 1 / 255;
  return {
    format,
    rowBytes,
    readRgb(x: number, y: number): [number, number, number] | null {
      const off = y * rowBytes + x * 4;
      if (off + 3 > data.byteLength) return null;
      return [data[off]! * scale, data[off + 1]! * scale, data[off + 2]! * scale];
    },
  };
}

function percentile(sorted: readonly number[], p: number): number {
  if (sorted.length === 0) return 0;
  if (sorted.length === 1) return sorted[0]!;
  const idx = clamp01(p) * (sorted.length - 1);
  const lo = Math.floor(idx);
  const hi = Math.min(sorted.length - 1, lo + 1);
  const t = idx - lo;
  return sorted[lo]! * (1 - t) + sorted[hi]! * t;
}

const ZERO_PERCENTILES: LumaPercentiles = { p01: 0, p05: 0, p25: 0, p50: 0, p75: 0, p95: 0, p99: 0 };

export function analyzePixels(
  buf: PixelBufferLike,
  opts: { roi?: NormalizedRoi; maxSamples?: number } = {},
): ImageAnalytics {
  const format = buf.format ?? 'rgba8';
  const w = buf.width;
  const h = buf.height;
  const requiredRowBytes = w * (format === 'rgba16' ? 8 : 4);
  const rowBytes = buf.rowBytes ?? requiredRowBytes;
  const requiredBytes = rowBytes * h;
  // Match the native agent's empty-analytics behavior for incomplete frames.
  // The test bridge also analyzes full-size frames, so do not apply the
  // compare-preview-only 4096-pixel dimension cap here.
  if (!Number.isSafeInteger(w) || !Number.isSafeInteger(h) || w <= 0 || h <= 0 ||
      (format !== 'rgba8' && format !== 'rgba16') || !Number.isSafeInteger(rowBytes) ||
      rowBytes < requiredRowBytes || !Number.isSafeInteger(requiredBytes) || requiredBytes > buf.data.byteLength) {
    return {
      width: buf.width,
      height: buf.height,
      format,
      sampleCount: 0,
      nonZeroPixels: 0,
      meanRgb: [0, 0, 0],
      stdDevRgb: [0, 0, 0],
      meanLuma: 0,
      minLuma: 0,
      maxLuma: 0,
      stdDevLuma: 0,
      clippedLowFraction: 0,
      clippedHighFraction: 0,
      clippedLowRgb: [0, 0, 0],
      clippedHighRgb: [0, 0, 0],
      meanChannelSpread: 0,
      maxChannelSpread: 0,
      lumaPercentiles: { ...ZERO_PERCENTILES },
      checksum: 2166136261,
      ...(opts.roi ? { roi: normalizeRoi(opts.roi) } : {}),
    };
  }

  const reader = pixelReader(buf);
  const { x0, y0, x1, y1, normalized } = roiBounds(w, h, opts.roi);
  const roiW = x1 - x0;
  const roiH = y1 - y0;
  const roiPixels = roiW * roiH;
  const maxSamples = Math.max(1, Math.floor(opts.maxSamples ?? 4096));
  const step = Math.max(1, Math.floor(roiPixels / maxSamples));

  let sampleCount = 0;
  let nonZeroPixels = 0;
  let sumR = 0;
  let sumG = 0;
  let sumB = 0;
  let sumSqR = 0;
  let sumSqG = 0;
  let sumSqB = 0;
  let sumL = 0;
  let sumSqL = 0;
  let minL = Number.POSITIVE_INFINITY;
  let maxL = Number.NEGATIVE_INFINITY;
  let lowLuma = 0;
  let highLuma = 0;
  let lowR = 0;
  let lowG = 0;
  let lowB = 0;
  let highR = 0;
  let highG = 0;
  let highB = 0;
  let sumSpread = 0;
  let maxSpread = 0;
  let checksum = 2166136261;
  const lumas: number[] = [];

  for (let p = 0; p < roiPixels; p += step) {
    const ry = Math.floor(p / roiW);
    const rx = p - ry * roiW;
    const rgb = reader.readRgb(x0 + rx, y0 + ry);
    if (!rgb) break;
    const [r, g, b] = rgb;
    const luma = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    sampleCount += 1;
    if (r > 0 || g > 0 || b > 0) nonZeroPixels += 1;
    sumR += r;
    sumG += g;
    sumB += b;
    sumSqR += r * r;
    sumSqG += g * g;
    sumSqB += b * b;
    sumL += luma;
    sumSqL += luma * luma;
    lumas.push(luma);
    if (luma < minL) minL = luma;
    if (luma > maxL) maxL = luma;
    if (luma <= 0.002) lowLuma += 1;
    if (luma >= 0.998) highLuma += 1;
    if (r <= 0.002) lowR += 1;
    if (g <= 0.002) lowG += 1;
    if (b <= 0.002) lowB += 1;
    if (r >= 0.998) highR += 1;
    if (g >= 0.998) highG += 1;
    if (b >= 0.998) highB += 1;
    const spread = Math.max(r, g, b) - Math.min(r, g, b);
    sumSpread += spread;
    if (spread > maxSpread) maxSpread = spread;

    checksum = Math.imul(checksum ^ Math.round(r * 255), 16777619) >>> 0;
    checksum = Math.imul(checksum ^ Math.round(g * 255), 16777619) >>> 0;
    checksum = Math.imul(checksum ^ Math.round(b * 255), 16777619) >>> 0;
  }

  if (sampleCount === 0) {
    return {
      width: buf.width,
      height: buf.height,
      format,
      sampleCount: 0,
      nonZeroPixels: 0,
      meanRgb: [0, 0, 0],
      stdDevRgb: [0, 0, 0],
      meanLuma: 0,
      minLuma: 0,
      maxLuma: 0,
      stdDevLuma: 0,
      clippedLowFraction: 0,
      clippedHighFraction: 0,
      clippedLowRgb: [0, 0, 0],
      clippedHighRgb: [0, 0, 0],
      meanChannelSpread: 0,
      maxChannelSpread: 0,
      lumaPercentiles: { ...ZERO_PERCENTILES },
      checksum,
      ...(normalized ? { roi: normalized } : {}),
    };
  }

  const inv = 1 / sampleCount;
  const meanR = sumR * inv;
  const meanG = sumG * inv;
  const meanB = sumB * inv;
  const meanLuma = sumL * inv;
  lumas.sort((a, b) => a - b);

  return {
    width: buf.width,
    height: buf.height,
    format,
    sampleCount,
    nonZeroPixels,
    meanRgb: [meanR, meanG, meanB],
    stdDevRgb: [
      Math.sqrt(Math.max(0, sumSqR * inv - meanR * meanR)),
      Math.sqrt(Math.max(0, sumSqG * inv - meanG * meanG)),
      Math.sqrt(Math.max(0, sumSqB * inv - meanB * meanB)),
    ],
    meanLuma,
    minLuma: minL,
    maxLuma: maxL,
    stdDevLuma: Math.sqrt(Math.max(0, sumSqL * inv - meanLuma * meanLuma)),
    clippedLowFraction: lowLuma * inv,
    clippedHighFraction: highLuma * inv,
    clippedLowRgb: [lowR * inv, lowG * inv, lowB * inv],
    clippedHighRgb: [highR * inv, highG * inv, highB * inv],
    meanChannelSpread: sumSpread * inv,
    maxChannelSpread: maxSpread,
    lumaPercentiles: {
      p01: percentile(lumas, 0.01),
      p05: percentile(lumas, 0.05),
      p25: percentile(lumas, 0.25),
      p50: percentile(lumas, 0.50),
      p75: percentile(lumas, 0.75),
      p95: percentile(lumas, 0.95),
      p99: percentile(lumas, 0.99),
    },
    checksum,
    ...(normalized ? { roi: normalized } : {}),
  };
}

export function diffPixels(
  a: PixelBufferLike,
  b: PixelBufferLike,
  opts: { roi?: NormalizedRoi; maxSamples?: number } = {},
): ImageDiffMetrics {
  const inspect = (buf: PixelBufferLike) => {
    const width = buf.width;
    const height = buf.height;
    const safeWidth = typeof width === 'number' && Number.isFinite(width) ? width : null;
    const safeHeight = typeof height === 'number' && Number.isFinite(height) ? height : null;
    let reason: string | null = null;
    if (
      typeof width !== 'number' || typeof height !== 'number' ||
      !Number.isInteger(width) || !Number.isInteger(height) ||
      width < 0 || height < 0 || width > 4096 || height > 4096
    ) {
      reason = 'invalid_dimensions';
    } else if (width === 0 || height === 0) {
      reason = 'zero_samples';
    }
    const format = buf.format ?? 'rgba8';
    if (!reason && format !== 'rgba8' && format !== 'rgba16') reason = 'invalid_format';
    if (!reason && !(buf.data instanceof Uint8Array)) reason = 'invalid_buffer';
    const pixelBytes = format === 'rgba16' ? 8 : 4;
    const requiredRowBytes = reason ? 0 : (width as number) * pixelBytes;
    const rowBytes = buf.rowBytes ?? requiredRowBytes;
    if (!reason && (!Number.isInteger(rowBytes) || rowBytes < requiredRowBytes)) reason = 'invalid_stride';
    if (!reason && rowBytes * (height as number) > buf.data.byteLength) reason = 'truncated_buffer';
    if (!reason && buf.data.byteLength === 0) reason = 'zero_samples';
    return {
      width: safeWidth,
      height: safeHeight,
      format,
      rowBytes,
      reason,
      validDimensions: reason !== 'invalid_dimensions' && reason !== 'zero_samples',
    };
  };
  const left = inspect(a);
  const right = inspect(b);
  const sameDimensions =
    left.validDimensions && right.validDimensions &&
    left.width === right.width && left.height === right.height;
  const invalidReason =
    left.reason === 'invalid_dimensions' || left.reason === 'invalid_format' || left.reason === 'invalid_buffer' || left.reason === 'invalid_stride' || left.reason === 'truncated_buffer'
      ? left.reason
      : right.reason === 'invalid_dimensions' || right.reason === 'invalid_format' || right.reason === 'invalid_buffer' || right.reason === 'invalid_stride' || right.reason === 'truncated_buffer'
        ? right.reason
        : left.reason === 'zero_samples' || right.reason === 'zero_samples'
          ? 'zero_samples'
          : null;
  const reason = invalidReason ?? (!sameDimensions ? 'dimensions_differ' : left.format !== right.format ? 'format_mismatch' : null);
  if (reason) {
    return {
      width: typeof b.width === 'number' ? b.width : 0,
      height: typeof b.height === 'number' ? b.height : 0,
      baselineWidth: left.width,
      baselineHeight: left.height,
      candidateWidth: right.width,
      candidateHeight: right.height,
      sameDimensions,
      comparable: false,
      reason,
      sampleCount: 0,
      meanAbsDiffRgb: null,
      maxAbsDiffRgb: null,
      meanLumaDelta: null,
      changedPixelFraction: null,
    };
  }
  const ra = pixelReader(a);
  const rb = pixelReader(b);
  const { x0, y0, x1, y1 } = roiBounds(a.width, a.height, opts.roi);
  const roiW = x1 - x0;
  const roiH = y1 - y0;
  const roiPixels = roiW * roiH;
  const maxSamples = Math.max(1, Math.floor(opts.maxSamples ?? 8192));
  const step = Math.max(1, Math.floor(roiPixels / maxSamples));

  let sampleCount = 0;
  let absR = 0;
  let absG = 0;
  let absB = 0;
  let maxR = 0;
  let maxG = 0;
  let maxB = 0;
  let lumaDeltaSum = 0;
  let changed = 0;
  const eps = 1 / 255;

  for (let p = 0; p < roiPixels; p += step) {
    const ry = Math.floor(p / roiW);
    const rx = p - ry * roiW;
    const pa = ra.readRgb(x0 + rx, y0 + ry);
    const pb = rb.readRgb(x0 + rx, y0 + ry);
    if (!pa || !pb) break;
    const dr = Math.abs(pb[0] - pa[0]);
    const dg = Math.abs(pb[1] - pa[1]);
    const db = Math.abs(pb[2] - pa[2]);
    sampleCount += 1;
    absR += dr;
    absG += dg;
    absB += db;
    if (dr > maxR) maxR = dr;
    if (dg > maxG) maxG = dg;
    if (db > maxB) maxB = db;
    if (dr > eps || dg > eps || db > eps) changed += 1;
    const la = 0.2126 * pa[0] + 0.7152 * pa[1] + 0.0722 * pa[2];
    const lb = 0.2126 * pb[0] + 0.7152 * pb[1] + 0.0722 * pb[2];
    lumaDeltaSum += lb - la;
  }

  if (sampleCount === 0) {
    return {
      width: b.width,
      height: b.height,
      baselineWidth: left.width,
      baselineHeight: left.height,
      candidateWidth: right.width,
      candidateHeight: right.height,
      sameDimensions: true,
      comparable: false,
      reason: 'zero_samples',
      sampleCount: 0,
      meanAbsDiffRgb: null,
      maxAbsDiffRgb: null,
      meanLumaDelta: null,
      changedPixelFraction: null,
    };
  }

  const inv = 1 / sampleCount;
  return {
    width: b.width,
    height: b.height,
    baselineWidth: left.width,
    baselineHeight: left.height,
    candidateWidth: right.width,
    candidateHeight: right.height,
    sameDimensions: true,
    comparable: true,
    reason: 'ok',
    sampleCount,
    meanAbsDiffRgb: [absR * inv, absG * inv, absB * inv],
    maxAbsDiffRgb: [maxR, maxG, maxB],
    meanLumaDelta: lumaDeltaSum * inv,
    changedPixelFraction: changed * inv,
  };
}
