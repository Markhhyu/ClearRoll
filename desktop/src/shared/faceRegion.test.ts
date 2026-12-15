import { expect, it } from 'vitest';
import { faceRegion } from './faceRegion';
import { createLocalAdjustment, maskWeight } from './localAdjust';
import { ADJUSTMENTS_DEFAULT } from './adjustments';
import { portraitRecipe } from './portraitLight';

const indices = [10,338,297,332,284,251,389,356,454,323,361,288,397,365,379,378,400,377,152,148,176,149,150,136,172,58,132,93,234,127,162,21,54,103,67,109];
function fixture() {
  const print = { width: 200, height: 200, colorSpace: 'srgb', data: new Uint8Array(200 * 200 * 4).fill(172) };
  const points = Array.from({ length: 478 }, () => ({ x: .5, y: .6 }));
  indices.forEach((index, i) => {
    const angle = i * Math.PI * 2 / indices.length;
    points[index] = { x: .5 + .25 * Math.sin(angle), y: .5 - .32 * Math.cos(angle) };
  });
  for (const i of [33,160,158,133,153,144]) points[i] = { x: .39, y: .43 };
  for (const i of [362,385,387,263,373,380]) points[i] = { x: .61, y: .43 };
  return { print, points };
}

it('rejects flat predictions, tiny landmarks, and incomplete face contours', () => {
  const { print, points } = fixture();
  expect(faceRegion(print, points)).toBeUndefined();
  expect(faceRegion(print, points.slice(0, 200))).toBeUndefined();
  points[454] = { ...points[234]! };
  expect(faceRegion(print, points)).toBeUndefined();
});

it('measures and grades the contour and protects eye and lip detail', () => {
  const { print, points } = fixture();
  for (let y = 82; y <= 89; y++) for (let x = 74; x <= 82; x++) {
    print.data.set([30, 30, 30, 255], (200 * y + x) * 4);
  }
  const region = faceRegion(print, points)!;
  const layer = portraitRecipe(ADJUSTMENTS_DEFAULT, print, region, ['fill', 'side', 'window']).layers[0]!;
  expect(layer.kind).toBe('brush');
  expect(maskWeight(layer, .39, .43)).toBe(0);
  expect(maskWeight(layer, .5, .6)).toBe(0);
  expect(maskWeight(layer, .38, .55)).toBeGreaterThan(.85);
  expect(maskWeight(layer, .23, .55)).toBe(0);
  const left = { ...createLocalAdjustment('brush'), strokes: region.mesh.left };
  expect(maskWeight(left, .38, .55)).toBeGreaterThan(.8);
  expect(maskWeight(left, .62, .55)).toBe(0);
});
