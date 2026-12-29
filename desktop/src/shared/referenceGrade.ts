// Display-referred estimates guide existing Layer 2 controls only. Always
// compare candidates on the real print. No LUT or film model is replaced.
import type { Adjustments } from './adjustments';
import { LAYER2_RANGES } from './params.generated';
import type { DisplayImage } from './displayImage';

export const controls = ['exposure', 'contrast', 'saturation', 'temperature', 'tint', 'shadows',
  'highlights', 'blackPoint', 'whitePoint', 'brightness'] as const;
type Control = typeof controls[number];
export type Sliders = Partial<Record<Control, number>>;
export function sliders(a: Adjustments) {
  return Object.fromEntries(controls.map(k => [k, a[k]])) as Record<Control, number>;
}
export function signature(image: DisplayImage) {
  const { data, width, height } = image;
  if (!width || !height || data.length !== width * height * 4 || image.format === 'rgba16') {
    throw new Error('Expected an 8-bit RGB preview');
  }
  const luminance: number[] = [];
  let warmth = 0, tint = 0, chroma = 0, weight = 0;
  const step = Math.max(1, Math.ceil(width * height / 32000));
  for (let i = 0; i < data.length; i += step * 4) {
    if (!data[i + 3]) continue;
    const r = data[i]! / 255, g = data[i + 1]! / 255, b = data[i + 2]! / 255;
    const l = .2126 * r + .7152 * g + .0722 * b;
    const c = Math.max(r, g, b) - Math.min(r, g, b);
    // Avoid treating a strongly saturated object as the scene illuminant.
    const w = Math.max(.01, l * (1 - l)) / (1 + 25 * c * c);
    warmth += w * (r - b);
    tint += w * ((r + b) / 2 - g);
    chroma += c;
    weight += w;
    luminance.push(l);
  }
  if (!weight) throw new Error('Empty preview');
  luminance.sort((a, b) => a - b);
  const q = (p: number) => luminance[Math.floor(p * (luminance.length - 1))]!;
  return { dark: q(.1), mid: q(.5), light: q(.9), warmth: warmth / weight,
    tint: tint / weight, chroma: chroma / luminance.length };
}
type Look = ReturnType<typeof signature>;
function mix(a: Look, b: Look, weight: number): Look {
  const out = { ...a };
  for (const k of Object.keys(out) as (keyof Look)[]) out[k] += (b[k] - a[k]) * weight;
  return out;
}
export function blend(reference: Look[], personal: Look[], weight: number) {
  const mean = (items: Look[]) => items.reduce((a, b, i) => mix(a, b, 1 / (i + 1)));
  if (!reference.length && !personal.length) return null;
  if (!personal.length) return mean(reference);
  if (!reference.length) return mean(personal);
  return mix(mean(reference), mean(personal), weight);
}
export function loss(a: Look, b: Look) {
  return Math.hypot(a.mid - b.mid, (a.dark - b.dark) * .6, (a.light - b.light) * .6,
    2 * (a.warmth - b.warmth), 2 * (a.tint - b.tint), a.chroma - b.chroma);
}
const bound = (v: number, range: number) => Math.min(range, Math.max(-range, v));

export function propose(base: Adjustments, source: Look, target: Look | null, amount: number, nudges: Sliders): Adjustments {
  const goal = mix(source, target ?? source, amount);
  const mid = goal.mid - source.mid;
  const width = goal.light - goal.dark - source.light + source.dark;
  const offsets: Sliders = {
    temperature: bound((goal.warmth - source.warmth) * 480, 45 * amount),
    tint: bound((goal.tint - source.tint) * 640, 35 * amount),
    exposure: bound(Math.log2((goal.mid + .15) / (source.mid + .15)), .85 * amount),
    saturation: bound(100 * (goal.chroma - source.chroma) / (.06 + source.chroma), 38 * amount),
    contrast: bound(width * 85, 28 * amount),
    shadows: bound((goal.dark - source.dark - mid + width * .25) * 95, 30 * amount),
    highlights: bound((goal.light - source.light - mid - width * .25) * 95, 30 * amount),
  };
  const result = { ...base };
  for (const k of controls) {
    const delta = (offsets[k] ?? 0) + (nudges[k] ?? 0) / (k === 'exposure' ? 100 : 1);
    const [min, max] = LAYER2_RANGES[k];
    if (delta) result[k] = +Math.max(min, Math.min(max, base[k] + delta)).toFixed(3);
  }
  // A zero-strength or clamped no-op must not reactivate stored adjustments.
  // Explicit slider changes still enable the grade for the preview.
  if (controls.some(k => result[k] !== base[k])) result.enabled = true;
  return result;
}
