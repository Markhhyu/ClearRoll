// histogram-core.ts — the counting itself, with no UI imports, so the Web
// Worker that runs it loads nothing but this file (a worker importing React
// through histogram.ts failed to start on a cold Vite dev server, and the
// histogram then never appeared).

export interface Histogram {
  r: Uint32Array;
  g: Uint32Array;
  b: Uint32Array;
  y: Uint32Array;
  /** Deduplicated count of pixels with at least one RGB channel at 0. */
  clippedLowAny?: number;
  /** Deduplicated count of pixels with at least one RGB channel at 255. */
  clippedHighAny?: number;
}

export function computeHistogram(px: Uint8Array): Histogram {
  const h: Histogram = {
    r: new Uint32Array(256),
    g: new Uint32Array(256),
    b: new Uint32Array(256),
    y: new Uint32Array(256),
    clippedLowAny: 0,
    clippedHighAny: 0,
  };
  let lowAny = 0;
  let highAny = 0;
  for (let i = 0; i < px.length; i += 4) {
    const r = px[i]!;
    const g = px[i + 1]!;
    const b = px[i + 2]!;
    h.r[r]!++;
    h.g[g]!++;
    h.b[b]!++;
    h.y[Math.round(0.2126 * r + 0.7152 * g + 0.0722 * b)]!++;
    if (r === 0 || g === 0 || b === 0) lowAny++;
    if (r === 255 || g === 255 || b === 255) highAny++;
  }
  h.clippedLowAny = lowAny;
  h.clippedHighAny = highAny;
  return h;
}

/** A moving average over the bins, so a 256-segment curve reads as a shape
 *  rather than a picket fence. The edges are weighted by what is actually
 *  there instead of being pulled to zero by missing neighbours. */
export function smoothBins(bins: Uint32Array, radius = 2): number[] {
  const n = bins.length;
  const out = new Array<number>(n);
  for (let i = 0; i < n; i++) {
    let sum = 0;
    let count = 0;
    for (let j = Math.max(0, i - radius); j <= Math.min(n - 1, i + radius); j++) {
      sum += bins[j]!;
      count++;
    }
    out[i] = sum / count;
  }
  return out;
}

/** Gaussian-weighted smoothing over histogram bins: removes boxcar stair-steps
 *  while preserving peak heights and edge mass. */
export function smoothBinsGaussian(bins: Uint32Array, radius = 3): number[] {
  const n = bins.length;
  if (n === 0) return [];
  const sigma = Math.max(0.8, radius * 0.55);
  const kernel: number[] = [];
  for (let d = -radius; d <= radius; d++) {
    kernel.push(Math.exp(-(d * d) / (2 * sigma * sigma)));
  }
  const out = new Array<number>(n);
  for (let i = 0; i < n; i++) {
    let sum = 0;
    let weight = 0;
    for (let d = -radius; d <= radius; d++) {
      const idx = i + d;
      if (idx >= 0 && idx < n) {
        const w = kernel[d + radius]!;
        sum += bins[idx]! * w;
        weight += w;
      }
    }
    out[i] = weight > 0 ? sum / weight : 0;
  }
  return out;
}

/** Build a filled histogram from linearly interpolated bin heights. */
export function histogramAreaPath(
  values: readonly number[],
  peak: number,
  width: number,
  height: number,
): string {
  const n = values.length;
  if (n === 0) return '';
  const safePeak = Math.max(1e-9, peak);
  const usableH = Math.max(1, height - 6);
  const count = Math.min(180, Math.max(64, Math.round(width)));
  let edge = '';
  for (let i = 0; i < count; i++) {
    const t = i / (count - 1);
    const fIdx = t * (n - 1);
    const i0 = Math.floor(fIdx);
    const i1 = Math.min(n - 1, i0 + 1);
    const frac = fIdx - i0;
    const v = (values[i0] ?? 0) * (1 - frac) + (values[i1] ?? 0) * frac;
    const x = t * width;
    const y = height - (Math.min(v, safePeak) / safePeak) * usableH;
    edge += (i === 0 ? 'M' : ' L') + `${x.toFixed(1)} ${y.toFixed(2)}`;
  }
  return `${edge} L${width} ${height} L0 ${height} Z`;
}

/** The ceiling the drawing uses: the 99.5th percentile bin, so a single spike
 *  does not flatten everything else. */
export function histogramPeak(values: Iterable<number>, quantile = 0.995): number {
  const sorted = [...values].sort((a, b) => a - b);
  if (!sorted.length) return 1;
  return Math.max(1, sorted[Math.floor(sorted.length * quantile)] ?? 1);
}

export type ClipChannelCombo = 'none' | 'r' | 'g' | 'b' | 'rg' | 'rb' | 'gb' | 'rgb';

export interface ChannelClipSummary {
  r: boolean;
  g: boolean;
  b: boolean;
  /** Deduplicated share (0..1) of pixels with at least one clipped RGB channel. */
  any: number;
}

export interface HistogramStats {
  mean: number;
  clippedLow: number;
  clippedHigh: number;
  lowChannels: ChannelClipSummary;
  highChannels: ChannelClipSummary;
  total: number;
}

export function clipCombination(c: Pick<ChannelClipSummary, 'r' | 'g' | 'b'>): ClipChannelCombo {
  const key = `${c.r ? 'r' : ''}${c.g ? 'g' : ''}${c.b ? 'b' : ''}`;
  return (key || 'none') as ClipChannelCombo;
}

const DEFAULT_CLIP_THRESHOLD = 0.0005;

/** Mean luma (0..1) and per-channel / deduplicated shares pinned at either end. */
export function histogramStats(h: Histogram, threshold = DEFAULT_CLIP_THRESHOLD): HistogramStats {
  const total = h.y.reduce((a, b) => a + b, 0);
  if (!total) {
    const empty: ChannelClipSummary = { r: false, g: false, b: false, any: 0 };
    return { mean: 0, clippedLow: 0, clippedHigh: 0, lowChannels: empty, highChannels: { ...empty }, total: 0 };
  }
  let weighted = 0;
  for (let i = 0; i < h.y.length; i++) weighted += i * h.y[i]!;
  const last = h.y.length - 1;
  const lowAnyCount = h.clippedLowAny ?? Math.min(total, Math.max(h.r[0] ?? 0, h.g[0] ?? 0, h.b[0] ?? 0, h.y[0] ?? 0));
  const highAnyCount = h.clippedHighAny ?? Math.min(total, Math.max(h.r[last] ?? 0, h.g[last] ?? 0, h.b[last] ?? 0, h.y[last] ?? 0));
  return {
    mean: weighted / total / 255,
    clippedLow: (h.y[0] ?? 0) / total,
    clippedHigh: (h.y[last] ?? 0) / total,
    lowChannels: {
      r: (h.r[0] ?? 0) / total > threshold,
      g: (h.g[0] ?? 0) / total > threshold,
      b: (h.b[0] ?? 0) / total > threshold,
      any: lowAnyCount / total,
    },
    highChannels: {
      r: (h.r[last] ?? 0) / total > threshold,
      g: (h.g[last] ?? 0) / total > threshold,
      b: (h.b[last] ?? 0) / total > threshold,
      any: highAnyCount / total,
    },
    total,
  };
}
