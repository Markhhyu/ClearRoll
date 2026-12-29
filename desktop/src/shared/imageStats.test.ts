import { describe, expect, it } from 'vitest';
import { analyzePixels, diffPixels } from './imageStats';

describe('imageStats', () => {
  it('computes per-channel RGB, clipping, spread, and percentiles for rgba8 and rgba16', () => {
    const rgba8 = new Uint8Array([
      255, 0, 0, 255,
      0, 255, 0, 255,
      0, 0, 0, 255,
      255, 255, 255, 255,
    ]);
    const stats = analyzePixels({ width: 2, height: 2, data: rgba8, format: 'rgba8' });
    expect(stats.sampleCount).toBe(4);
    expect(stats.nonZeroPixels).toBe(3);
    expect(stats.meanRgb[0]).toBeCloseTo(0.5, 4);
    expect(stats.meanRgb[1]).toBeCloseTo(0.5, 4);
    expect(stats.meanRgb[2]).toBeCloseTo(0.25, 4);
    expect(stats.clippedLowFraction).toBeCloseTo(0.25, 4);
    expect(stats.clippedHighFraction).toBeCloseTo(0.25, 4);
    expect(stats.maxChannelSpread).toBeCloseTo(1.0, 4);
    expect(stats.lumaPercentiles.p50).toBeCloseTo((0.2126 + 0.7152) / 2, 3);

    const u16 = new Uint16Array([
      0, 0, 0, 65535,
      0, 0, 0, 0, // row padding u16 words (4 u16 = 8 bytes)
      65535, 65535, 65535, 65535,
      0, 0, 0, 0,
    ]);
    const padded = analyzePixels({
      width: 1,
      height: 2,
      data: new Uint8Array(u16.buffer),
      format: 'rgba16',
      rowBytes: 16,
    });
    expect(padded.sampleCount).toBe(2);
    expect(padded.meanLuma).toBeCloseTo(0.5, 5);
    expect(padded.meanChannelSpread).toBe(0);
  });

  it('supports ROI slicing and A/B pixel diffs', () => {
    const a = new Uint8Array([
      255, 0, 0, 255, 255, 0, 0, 255,
      0, 255, 0, 255, 0, 255, 0, 255,
    ]);
    const b = new Uint8Array([
      255, 0, 0, 255, 255, 0, 0, 255,
      255, 255, 255, 255, 255, 255, 255, 255,
    ]);
    const bottom = analyzePixels(
      { width: 2, height: 2, data: a, format: 'rgba8' },
      { roi: { x: 0, y: 0.5, width: 1, height: 0.5 } },
    );
    expect(bottom.sampleCount).toBe(2);
    expect(bottom.meanRgb[1]).toBeCloseTo(1, 5);
    expect(bottom.meanRgb[0]).toBe(0);

    const d = diffPixels(
      { width: 2, height: 2, data: a, format: 'rgba8' },
      { width: 2, height: 2, data: b, format: 'rgba8' },
    );
    expect(d.sameDimensions).toBe(true);
    expect(d.comparable).toBe(true);
    expect(d.reason).toBe('ok');
    expect(d.baselineWidth).toBe(2);
    expect(d.candidateWidth).toBe(2);
    expect(d.changedPixelFraction).toBeCloseTo(0.5, 4);
    expect(d.meanAbsDiffRgb?.[0]).toBeCloseTo(0.5, 4);
    expect(d.maxAbsDiffRgb?.[2]).toBeCloseTo(1.0, 4);
    expect(d.meanLumaDelta).toBeGreaterThan(0);

    const mismatch = diffPixels(
      { width: 2, height: 2, data: a, format: 'rgba8' },
      { width: 4, height: 2, data: new Uint8Array(32), format: 'rgba8' },
    );
    expect(mismatch.sameDimensions).toBe(false);
    expect(mismatch.comparable).toBe(false);
    expect(mismatch.reason).toBe('dimensions_differ');
    expect(mismatch.sampleCount).toBe(0);
    expect(mismatch.meanAbsDiffRgb).toBeNull();
    expect(mismatch.maxAbsDiffRgb).toBeNull();
    expect(mismatch.meanLumaDelta).toBeNull();
    expect(mismatch.changedPixelFraction).toBeNull();
  });

  it('marks zero-sample, truncated and invalid buffers incomparable without numeric zeroes', () => {
    const empty = diffPixels(
      { width: 2, height: 2, data: new Uint8Array(0), format: 'rgba8' },
      { width: 2, height: 2, data: new Uint8Array(16), format: 'rgba8' },
    );
    expect(empty).toMatchObject({ comparable: false, sampleCount: 0, meanAbsDiffRgb: null, maxAbsDiffRgb: null });
    expect(empty.reason.length).toBeGreaterThan(0);

    const zero = diffPixels(
      { width: 0, height: 0, data: new Uint8Array(0), format: 'rgba8' },
      { width: 0, height: 0, data: new Uint8Array(0), format: 'rgba8' },
    );
    expect(zero).toMatchObject({ comparable: false, sampleCount: 0, changedPixelFraction: null });
    expect(zero.reason.length).toBeGreaterThan(0);

    const truncated = diffPixels(
      { width: 2, height: 2, data: new Uint8Array(8), format: 'rgba8' },
      { width: 2, height: 2, data: new Uint8Array(16), format: 'rgba8' },
    );
    expect(truncated.comparable).toBe(false);
    expect(truncated.meanAbsDiffRgb).toBeNull();

    for (const width of [-1, Number.NaN, 5000]) {
      const bad = diffPixels(
        { width, height: 2, data: new Uint8Array(16), format: 'rgba8' },
        { width: 2, height: 2, data: new Uint8Array(16), format: 'rgba8' },
      );
      expect(bad.comparable).toBe(false);
      expect(bad.meanAbsDiffRgb).toBeNull();
    }
    const badStride = diffPixels(
      { width: 2, height: 2, data: new Uint8Array(16), format: 'rgba8', rowBytes: 4 },
      { width: 2, height: 2, data: new Uint8Array(16), format: 'rgba8' },
    );
    expect(badStride).toMatchObject({ comparable: false, reason: 'invalid_stride', meanAbsDiffRgb: null });
  });
});

it('does not report partial statistics for a truncated or invalid preview', () => {
  const red = new Uint8Array([255, 0, 0, 255]);
  for (const input of [
    { width: 2, height: 1, data: red },
    { width: 1, height: 2, data: new Uint8Array(12), rowBytes: 8 },
    { width: 1, height: 1, data: red, rowBytes: 3 },
    { width: 1, height: 1, data: red, rowBytes: 4.5 },
    { width: 1.5, height: 1, data: red },
    { width: Number.NaN, height: 1, data: red },
  ]) {
    const result = analyzePixels(input);
    expect(result).toMatchObject({
      sampleCount: 0, nonZeroPixels: 0, meanRgb: [0, 0, 0], checksum: 2166136261,
    });
  }
  // The test bridge can analyze larger valid frames than compare_preview.
  const data = new Uint8Array(5000 * 4).fill(255);
  expect(analyzePixels({ width: 5000, height: 1, data }).sampleCount).toBeGreaterThan(0);
});
