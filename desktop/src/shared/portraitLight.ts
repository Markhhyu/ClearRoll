// Portrait lighting is an editable Layer 2 recipe. The caller supplies the
// face position in the cropped print, never in sensor coordinates.
import type { Adjustments } from './adjustments';
import type { DisplayImage } from './displayImage';
import type { FaceRegion } from './faceRegion';
import { maskWeight, clampLocalAdjustment, createLocalAdjustment, LOCAL_MAX_LAYERS, type LocalAdjustment } from './localAdjust';

export interface Portrait {
  mesh?: FaceRegion['mesh'];
  x: number;
  y: number;
  width: number;
  style?: 'fresh' | 'natural' | 'backlight';
  amount?: number;
  window?: 'protect' | 'keep';
}
export type AutoPortrait = Pick<Portrait, 'style' | 'amount' | 'window'>;
const ids = ['clearroll-portrait-fill', 'clearroll-portrait-side', 'clearroll-portrait-window'] as const;
export const portraitLayers = (a: Adjustments) => (a.local ?? []).filter(l => ids.some(id => id === l.id));
export function withoutPortrait(a: Adjustments) {
  return portraitLayers(a).length ? { ...a, local: a.local?.filter(l => !ids.some(id => id === l.id)) } : a;
}

const bounded = (v: number, max: number) => Math.min(max, Math.max(0, v));
const round = (v: number) => +v.toFixed(3);
function percentile(values: number[], p: number) {
  values.sort((a, b) => a - b);
  return values[Math.floor((values.length - 1) * p)] ?? 0;
}

export function faceBox({ width, height }: Pick<DisplayImage, 'width' | 'height'>, p: Portrait) {
  const half = Math.min(width, height) * p.width / 200;
  return { cx: p.x / 100, cy: p.y / 100, rx: half / width, ry: 1.3 * half / height };
}

export function portraitMeter(print: DisplayImage, p: Portrait) {
  const { width, height, data } = print;
  if (data.length !== width * height * 4 || print.format === 'rgba16' ||
      !(p.width >= 6 && p.width <= 95 && p.x >= 0 && p.x <= 100 && p.y >= 0 && p.y <= 100)) {
    throw new Error('Invalid portrait region or preview');
  }
  const { cx, cy, rx, ry } = faceBox(print, p);
  const face: number[] = [], peaks: number[] = [], left: number[] = [], right: number[] = [], outside: number[] = [];
  const mask = p.mesh && { ...createLocalAdjustment('brush'), strokes: p.mesh.full };
  let clipped = 0, warm = 0, green = 0;
  for (let y = 0; y < height; y++) {
    const dy = ((y + .5) / height - cy) / ry;
    for (let x = 0; x < width; x++) {
      const dx = ((x + .5) / width - cx) / rx;
      const d2 = dx * dx + dy * dy;
      const i = 4 * (y * width + x);
      if (!data[i + 3]) continue;
      const r = data[i]!, g = data[i + 1]!, b = data[i + 2]!;
      const luma = (r * .2126 + g * .7152 + b * .0722) / 255;
      if (d2 > 3 && !(x % 4 || y % 4)) outside.push(luma);
      if (mask ? d2 > 4 || maskWeight(mask, (x + .5) / width, (y + .5) / height, width / height) < .55 : d2 > .78) continue;
      const peak = Math.max(r, g, b);
      face.push(luma);
      peaks.push(peak / 255);
      if (peak >= 253) clipped++;
      const position = p.mesh ? 2 * p.mesh.project(x + .5, y + .5) / p.mesh.span : dx;
      if (Math.abs(position) > .1) (position < 0 ? left : right).push(luma);
      if (luma > .18 && luma < .9) {
        if (r > g && g > b && r - b > 55) warm++;
        if (g > (r + b) / 2 + 9 && g > b) green++;
      }
    }
  }
  if (face.length < 64 || left.length < 8 || right.length < 8) throw new Error('portrait.region');
  return {
    median: round(percentile(face, .5)), dark: round(percentile(face, .2)),
    peak: round(percentile(peaks, .97)), clipped: round(clipped / face.length),
    left: round(percentile(left, .5)), right: round(percentile(right, .5)),
    background: round(percentile(outside, .88)), warm: warm / face.length, green: green / face.length,
  };
}


// Bounded creative defaults, measured on display sRGB. Relative lift keeps
// naturally dark tones distinct. Never force every face to a fixed brightness.
export function portraitRecipe(base: Adjustments, print: DisplayImage, p: Portrait, names: readonly string[], linear = true) {
  const m = portraitMeter(print, p);
  const { cx, cy, rx, ry } = faceBox(print, p);
  const style = p.style ?? 'fresh';
  const amount = bounded((p.amount ?? 70) / 100, 1);
  const fresh = style === 'fresh';
  const windowGap = bounded(m.background - m.median, .7);
  const backlit = style === 'backlight' || (fresh && windowGap > .32);
  const headroom = bounded((.99 - m.peak) / .23, 1);
  const shade = bounded((.56 - m.dark) * 2.2, 1);
  const airy = !!p.mesh && fresh;
  const bright = bounded(((airy ? .83 : .78) - m.median) / .32, 1);
  const lift = (fresh ? .16 : .07) + shade * (style === 'backlight' ? .28 : .15) + windowGap * (backlit ? .85 : .32);
  const exposure = bright * lift * (.42 + .58 * headroom);
  const layers: LocalAdjustment[] = [];
  function add(index: 0 | 1 | 2, patch: Partial<LocalAdjustment>) {
    const strokes = p.mesh && index !== 2 ? (index === 0 ? p.mesh.full : m.left < m.right ? p.mesh.left : p.mesh.right) : undefined;
    const layer = clampLocalAdjustment({
      ...createLocalAdjustment(strokes ? 'brush' : 'radial'), id: ids[index], name: names[index],
      cx, cy, radius: rx * 1.48, radiusY: ry * 1.48, feather: 1.36,
      opacity: amount, ...patch, ...(strokes && { strokes }),
    });
    // PV1 ignores opacity and luminance range. Scale its supported controls
    // directly and keep the sidecar free of dormant PV2 range settings.
    if (!linear) {
      delete layer.opacity;
      delete layer.lumaLow;
      delete layer.lumaHigh;
      delete layer.lumaFeather;
      for (const key of ['exposure', 'shadows', 'highlights', 'saturation', 'tint'] as const) {
        layer[key] = round(layer[key] * amount);
      }
    }
    layers.push(layer);
  }
  if (!amount) return { next: base, meter: m, layers };
  add(0, {
    exposure: round(exposure), shadows: Math.round(shade * (backlit ? 15 : 8)),
    highlights: -Math.round((1 - headroom) * (airy && m.peak < .92 ? 5 : 13) + exposure * 9),
    saturation: fresh ? -Math.round(2 + 5 * m.warm) : 0,
    tint: fresh ? Math.round(6 * m.green) : 0,
    lumaLow: .18, lumaHigh: .81, lumaFeather: .07,
  });
  const split = Math.abs(m.left - m.right);
  if (split > .085 && Math.min(m.left, m.right) < (airy ? .68 : .6)) {
    add(1, {
      cx: cx + (m.left < m.right ? -.43 : .43) * rx, radius: .86 * rx, radiusY: ry * 1.12,
      feather: 1.65, exposure: round(Math.min(split * .95, .33)),
      lumaLow: .2, lumaHigh: .72, lumaFeather: .09,
    });
  }
  if (p.window !== 'keep' && m.background > .78 && windowGap > .15) {
    add(2, {
      invert: true, radius: rx * 1.95, radiusY: ry * 1.95, feather: .94,
      highlights: -Math.round(6 + 17 * windowGap), lumaLow: .72, lumaFeather: .075,
    });
  }
  const local = [...(withoutPortrait(base).local ?? []), ...layers];
  if (local.length > LOCAL_MAX_LAYERS) throw new Error('portrait.full');
  return { next: { ...base, local }, meter: m, layers };
}
