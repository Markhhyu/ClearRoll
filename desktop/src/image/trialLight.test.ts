import { describe, expect, it } from 'vitest';
import { dimTrial, matchTrialLight } from './trialLight';

const sample = (pixels: number[], colorSpace = 'sRGB') =>
  ({ width: pixels.length / 4, height: 1, data: Uint8Array.from(pixels), colorSpace });
const grey = (code: number) => sample([code, code, code, 255]);

describe('three-print comparison light', () => {
  it('matches independent 18% and 9% grey codes to within the 8-bit quantization step', () => {
    const a = grey(118), b = grey(85);
    const [left, right] = matchTrialLight(a, b)!;
    expect(Math.abs(left + 1)).toBeLessThan(.02);
    expect(right).toBe(0);
    expect(matchTrialLight(b, a)![1]).toBeCloseTo(left, 8);
    expect(matchTrialLight(a, a)).toEqual([0, 0]);
    expect(dimTrial(a, left).data).toEqual(b.data);
    expect(dimTrial(a, 0)).toBe(a);
    expect(a.data).toEqual(grey(118).data);
  });

  it('applies the whole-image offset to a different highlight region while preserving alpha', () => {
    const stops = matchTrialLight(grey(118), grey(85))![0];
    const detail = sample([255, 0, 0, 120, 0, 255, 0, 255]);
    expect(Array.from(dimTrial(detail, stops).data)).toEqual([188, 0, 0, 120, 0, 188, 0, 255]);
    expect(detail.data[0]).toBe(255);
    expect(dimTrial({ ...detail, format: 'rgba16', width: 1, data: new Uint8Array(8).fill(255) }, -1).data)
      .toEqual(Uint8Array.of(188, 188, 188, 255));
  });

  it('uses the declared primaries and excludes transparent pixels from both averages', () => {
    const red = (space: string) => sample([255, 0, 0, 255, 255, 255, 255, 0], space);
    const white = (space: string) => sample([255, 255, 255, 255, 0, 0, 0, 0], space);
    expect(matchTrialLight(red('sRGB'), white('sRGB'))![1]).toBeCloseTo(Math.log2(.21264), 4);
    expect(matchTrialLight(red('Display P3'), white('display-p3'))![1]).toBeCloseTo(Math.log2(.22897), 4);
    expect(matchTrialLight(red('sRGB'), white('Display P3'))).toBeNull();
    expect(matchTrialLight(grey(0), grey(122))).toBeNull();
    expect(matchTrialLight(grey(122), red('sRGB'))).toBeNull();
    expect(matchTrialLight(grey(122), sample([80, 80, 80, 0]))).toBeNull();
  });
});
