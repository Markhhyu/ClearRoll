import { describe, expect, test } from 'vitest';
import { previewResizeTaps } from './previewResize';

describe('viewport Mitchell downscaling', () => {
  test('normalizes every footprint, including both clipped edges', () => {
    const { ranges, weights } = previewResizeTaps(101, 27);
    for (let i = 0; i < 27; i++) {
      const [first, offset, count] = ranges.subarray(i * 3, i * 3 + 3);
      expect(first! + count!).toBeLessThanOrEqual(101);
      expect(weights.subarray(offset!, offset! + count!).reduce((a, b) => a + b, 0)).toBeCloseTo(1, 6);
    }
  });

  test('rejects the phase of stripes at a fourfold size reduction', () => {
    const { ranges, weights } = previewResizeTaps(128, 32);
    const [first, offset, count] = ranges.subarray(16 * 3, 16 * 3 + 3);
    const plane = (phase: number) => weights.subarray(offset!, offset! + count!)
      .reduce((sum, w, i) => sum + ((first! + i) % 4 === phase ? w : 0), 0);
    expect(plane(0)).toBeCloseTo(0.25, 2);
    expect(plane(1)).toBeCloseTo(0.25, 2);
  });
});
