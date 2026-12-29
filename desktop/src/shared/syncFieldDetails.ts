import { CURVE_CHANNELS, HSL_BANDS, type ColorZone, type CurveChannel, type CurvePoint, type HslBand, type HslMix,
  type ParametricCurves } from './adjustments.ts';
import { jsonEqual } from './params.ts';
import type { Sidecar } from './sidecar.ts';

type Detail =
  | { kind: 'hsl'; band: HslBand; axis: keyof HslMix; before: string; after: string }
  | { kind: 'wheel'; zone: 'master' | 'shadows' | 'midtones' | 'highlights'; axis: keyof ColorZone; before: string; after: string }
  | { kind: 'balance'; before: string; after: string }
  | { kind: 'vignette'; axis: 'amount' | 'midpoint'; before: string; after: string }
  | { kind: 'zone'; zone: keyof ParametricCurves; before: string; after: string }
  | { kind: 'channel'; channel: CurveChannel; before?: string; after?: string };

// Large curves may contain thousands of generated samples. Only show the
// channel in that case. For manual curves keep the exact control points.
function points(values: CurvePoint[]) {
  if (values.length > 5) return undefined;
  return values.map(([x, y]) => '(' + x + ', ' + y + ')').join(' ');
}

// Only inspect known, projected fields. Do not walk raw/extension properties
// or expose an entire recipe, sampled table, or LUT in the preview.
export function syncFieldDetails(path: string, before: Sidecar, after: Sidecar) {
  const details: Detail[] = [];
  const a = before.adjustments, b = after.adjustments;
  if (path === 'adjustments.hsl') {
    for (const [i, band] of HSL_BANDS.entries()) {
      for (const axis of ['hue', 'sat', 'lum'] as const) {
        const left = a.hsl[axis][i], right = b.hsl[axis][i];
        if (left !== right) details.push({ kind: 'hsl', band, axis, before: String(left), after: String(right) });
      }
    }
  }
  if (path === 'adjustments.colorBalance') {
    const left = a.colorBalance, right = b.colorBalance;
    for (const zone of ['master', 'shadows', 'midtones', 'highlights'] as const) {
      for (const axis of ['hue', 'saturation', 'luminance'] as const) {
        const from = left[zone][axis], to = right[zone][axis];
        if (from !== to) details.push({ kind: 'wheel', zone, axis, before: String(from), after: String(to) });
      }
    }
    if (left.balance !== right.balance) {
      details.push({ kind: 'balance', before: String(left.balance), after: String(right.balance) });
    }
  }
  if (path === 'adjustments.vignette') {
    for (const axis of ['amount', 'midpoint'] as const) {
      const left = a.vignette[axis], right = b.vignette[axis];
      if (left !== right) details.push({ kind: 'vignette', axis, before: String(left), after: String(right) });
    }
  }
  if (path === 'adjustments.curves') {
    for (const zone of ['highlights', 'lights', 'darks', 'shadows'] as const) {
      const left = a.curves.parametric[zone], right = b.curves.parametric[zone];
      if (left !== right) details.push({ kind: 'zone', zone, before: String(left), after: String(right) });
    }
  }
  if (path === 'adjustments.curves' || path === 'params.decodeCurve') {
    const left = path === 'adjustments.curves' ? a.curves : before.params.decodeCurve;
    const right = path === 'adjustments.curves' ? b.curves : after.params.decodeCurve;
    for (const channel of CURVE_CHANNELS) {
      const first = left[channel].points, next = right[channel].points;
      if (!jsonEqual(first, next)) {
        details.push({ kind: 'channel', channel, before: points(first), after: points(next) });
      }
    }
  }
  return details.length ? details : undefined;
}
