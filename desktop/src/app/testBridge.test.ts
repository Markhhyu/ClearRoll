import { describe, expect, it } from 'vitest';
import { computeFramePixelStats } from './testBridge';

describe('computeFramePixelStats', () => {
  it('computes deterministic luma, RGB stats, channel spread, and checksum for rgba8 and rgba16 buffers', () => {
    const rgba8 = new Uint8Array([
      255, 0, 0, 255,
      0, 255, 0, 255,
      0, 0, 255, 255,
      128, 128, 128, 255,
    ]);
    const stats8 = computeFramePixelStats({
      width: 2,
      height: 2,
      data: rgba8,
      format: 'rgba8',
      colorSpace: 'sRGB',
      tier: 'live',
    });
    expect(stats8.sampleCount).toBe(4);
    expect(stats8.nonZeroPixels).toBe(4);
    expect(stats8.minLuma).toBeCloseTo(0.0722, 3);
    expect(stats8.maxLuma).toBeCloseTo(0.7152, 3);
    expect(stats8.stdDevLuma).toBeGreaterThan(0.1);
    expect(stats8.checksum).toBeGreaterThan(0);
    expect(stats8.maxChannelSpread).toBeCloseTo(1.0, 4);

    const roiTop = computeFramePixelStats(
      {
        width: 2,
        height: 2,
        data: rgba8,
        format: 'rgba8',
        colorSpace: 'sRGB',
        tier: 'live',
      },
      { x: 0, y: 0, width: 1, height: 0.5 },
    );
    expect(roiTop.sampleCount).toBe(2);
    expect(roiTop.meanRgb[2]).toBe(0);

    const u16 = new Uint16Array([
      0, 0, 0, 65535,
      65535, 65535, 65535, 65535,
    ]);
    const stats16 = computeFramePixelStats({
      width: 2,
      height: 1,
      data: new Uint8Array(u16.buffer),
      format: 'rgba16',
      colorSpace: 'Display P3',
      tier: 'full',
    });
    expect(stats16.format).toBe('rgba16');
    expect(stats16.nonZeroPixels).toBe(1);
    expect(stats16.minLuma).toBe(0);
    expect(stats16.maxLuma).toBeCloseTo(1, 5);
    expect(stats16.meanLuma).toBeCloseTo(0.5, 5);
    expect(stats16.meanChannelSpread).toBe(0);
  });
});
