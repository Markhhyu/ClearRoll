// MediaPipe Face Landmarker topology, in displayed print coordinates.
// Project onto the cheek axis so a tilted face gets the same left/right fill.
import type { DisplayImage } from './displayImage';
import type { BrushStroke } from './localAdjust';

type Point = { x: number; y: number };
const contour = [10,338,297,332,284,251,389,356,454,323,361,288,397,365,379,378,400,377,152,148,176,149,150,136,172,58,132,93,234,127,162,21,54,103,67,109];
const features = [
  [33,160,158,133,153,144,33], [362,385,387,263,373,380,362],
  [70,63,105,66,107], [336,296,334,293,300],
  [61,37,0,267,291,314,17,84,61], [61,13,291],
];

export function faceRegion(print: DisplayImage, landmarks: readonly Point[]) {
  const { width: w, height: h } = print;
  const short = Math.min(w, h);
  const pts = landmarks.map(p => ({ x: p.x * w, y: p.y * h }));
  if (pts.length < 468 || pts.some(p => !Number.isFinite(p.x + p.y))) return;
  const l = pts[234]!, r = pts[454]!;
  const span = Math.hypot(r.x - l.x, r.y - l.y);
  if (span < Math.max(34, short * .065) || span > short * .94) return;
  const ux = (r.x - l.x) / span, uy = (r.y - l.y) / span;
  const mid = { x: (l.x + r.x) / 2, y: (l.y + r.y) / 2 };
  const project = (x: number, y: number) => (x - mid.x) * ux + (y - mid.y) * uy;
  const outline = contour.map(i => {
    const { x, y } = pts[i]!;
    return { x: project(x, y), y: (y - mid.y) * ux - (x - mid.x) * uy };
  });
  const top = Math.min(...outline.map(p => p.y)), bottom = Math.max(...outline.map(p => p.y));
  if (bottom - top < span * .8 || bottom - top > span * 2.1 ||
      contour.some(i => pts[i]!.x < 0 || pts[i]!.x >= w || pts[i]!.y < 0 || pts[i]!.y >= h)) return;
  const point = (x: number, y: number): [number, number] =>
    [+(x / w).toFixed(6), +(y / h).toFixed(6)];
  const unproject = (x: number, y: number) => point(mid.x + x * ux - y * uy, mid.y + x * uy + y * ux);
  const luminance = (x: number, y: number) => {
    const i = 4 * (Math.floor(y) * w + Math.floor(x));
    return .213 * print.data[i]! + .715 * print.data[i + 1]! + .072 * print.data[i + 2]!;
  };
  // Do not accept a landmark prediction on a flat patch. Check local eye
  // detail in the actual image, independently of the model confidence.
  const contrast = (a: number, b: number) => {
    const x = (pts[a]!.x + pts[b]!.x) / 2, y = (pts[a]!.y + pts[b]!.y) / 2;
    const radius = Math.ceil(span * .075);
    const values: number[] = [];
    for (let j = -radius; j <= radius; j++) for (let i = -radius; i <= radius; i++) {
      if (x + i >= 0 && x + i < w && y + j >= 0 && y + j < h) values.push(luminance(x + i, y + j));
    }
    values.sort((a, b) => a - b);
    return values[Math.floor(values.length * .9)]! - values[Math.floor(values.length * .1)]!;
  };
  if (!(Math.max(contrast(33, 133), contrast(362, 263)) > 16)) return;
  // Avoid lifting a dark fringe over the forehead. Use a relative threshold
  // sampled from this face, independent of the overall exposure or skin tone.
  const cheek = [50, 280, 205, 425].map(i => luminance(pts[i]!.x, pts[i]!.y)).sort((a, b) => a - b);
  const fringe = [67, 109, 10, 338, 297].map(i =>
    luminance(pts[i]!.x * .8 + mid.x * .2, pts[i]!.y * .8 + mid.y * .2)).sort((a, b) => a - b);
  const brow = [105, 334].map(i => (pts[i]!.y - mid.y) * ux - (pts[i]!.x - mid.x) * uy);
  const upper = fringe[2]! < cheek[2]! * .6 ? Math.max(top, Math.min(...brow) - .04 * span) : top;
  const exclusions = features.map((indices, index) => ({
    points: indices.map(i => point(pts[i]!.x, pts[i]!.y)), erase: true,
    radius: span / short * (index < 2 ? .069 : index < 4 ? .047 : .058), feather: .76,
  }));
  // Overlapping soft brush strokes follow the jaw and temples. Keep the
  // brush centres inside the outline to avoid a hard edge against the hair.
  function strokes(side: 'full' | 'left' | 'right') {
    const out: BrushStroke[] = [];
    const radius = span * (side === 'full' ? .105 : .135);
    for (let y = upper + radius * .83; y < bottom - radius * .56; y += radius * .62) {
      const cuts: number[] = [];
      outline.forEach((a, i) => {
        const b = outline[(i + 1) % outline.length]!;
        if ((a.y > y) !== (b.y > y)) cuts.push(a.x + (b.x - a.x) * (y - a.y) / (b.y - a.y));
      });
      if (cuts.length < 2) continue;
      const start = Math.max(Math.min(...cuts) + radius * .75, side === 'right' ? radius * .45 : -span);
      const end = Math.min(Math.max(...cuts) - radius * .75, side === 'left' ? -radius * .45 : span);
      if (start < end) out.push({ points: [unproject(start, y), unproject(end, y)], radius: radius / short, feather: .65 });
    }
    return [...out, ...exclusions];
  }
  const full = strokes('full');
  if (full.length < exclusions.length + 5) return;
  return {
    x: mid.x / w * 100, y: mid.y / h * 100, width: span / short * 100,
    mesh: { full, left: strokes('left'), right: strokes('right'), project, span },
  };
}
export type FaceRegion = NonNullable<ReturnType<typeof faceRegion>>;
