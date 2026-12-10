// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLanguage } from '../i18n';
import { computeHistogram, histogramCurvePaths, smoothBinsGaussian } from './histogram-core';
import { HistogramOverlay } from './HistogramOverlay';

function makePixels(rgb: [number, number, number][]): Uint8Array {
  const px = new Uint8Array(rgb.length * 4);
  rgb.forEach(([r, g, b], i) => {
    px[i * 4] = r;
    px[i * 4 + 1] = g;
    px[i * 4 + 2] = b;
    px[i * 4 + 3] = 255;
  });
  return px;
}

describe('HistogramOverlay', () => {
  let div: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('React', React);
    setLanguage('english');
    div = document.createElement('div');
    document.body.append(div);
    root = createRoot(div);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    div.remove();
    vi.unstubAllGlobals();
  });

  it('preserves the 4-path E2E selector contract and renders crisp edge contours', async () => {
    const h = computeHistogram(makePixels([[40, 80, 120], [120, 150, 180], [200, 160, 100]]));
    await act(async () => root.render(<HistogramOverlay h={h} />));

    const filled = div.querySelectorAll('[data-testid="histogram"] :is(.hist-luma, .hist-channel)');
    expect(filled).toHaveLength(4);
    for (const path of filled) {
      const d = path.getAttribute('d') ?? '';
      const samples = Array.from(d.matchAll(/L[\d.]+ ([\d.]+)/g), (m) => Number(m[1]));
      expect(samples.length).toBeGreaterThan(50);
      expect(Math.min(...samples)).toBeLessThan(Math.max(...samples));
    }

    expect(div.querySelectorAll('[data-testid="histogram"] .hist-edge')).toHaveLength(4);
    expect(div.querySelector('[data-testid="histogram-clip-low"]')).toBeNull();
    expect(div.querySelector('[data-testid="histogram-clip-high"]')).toBeNull();
  });

  it('shows clipping indicators and invokes onHide when the collapse button is clicked', async () => {
    const h = computeHistogram(makePixels([[0, 0, 0], [128, 128, 128], [255, 255, 255]]));
    const onHide = vi.fn();
    await act(async () => root.render(<HistogramOverlay h={h} onHide={onHide} />));

    expect(div.querySelector('[data-testid="histogram-clip-low"]')).not.toBeNull();
    expect(div.querySelector('[data-testid="histogram-clip-high"]')).not.toBeNull();

    const btn = div.querySelector('[data-testid="histogram-hide"]') as HTMLButtonElement;
    expect(btn).not.toBeNull();
    await act(async () => {
      btn.click();
    });
    expect(onHide).toHaveBeenCalledTimes(1);
  });

  it('Gaussian smoothing preserves peak symmetry and builds valid quadratic SVG curves', () => {
    const bins = new Uint32Array(256);
    bins[128] = 100;
    const smooth = smoothBinsGaussian(bins, 3);
    expect(smooth[128]).toBeGreaterThan(smooth[127]!);
    expect(smooth[127]).toBeCloseTo(smooth[129]!, 6);
    const paths = histogramCurvePaths(bins, 100, 216, 74);
    expect(paths.stroke.startsWith('M0.0')).toBe(true);
    expect(paths.area.endsWith('L216 74 L0 74 Z')).toBe(true);
  });
});
