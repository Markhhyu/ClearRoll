// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { setLanguage } from '../i18n';
import { computeHistogram, histogramAreaPath, smoothBinsGaussian } from './histogram-core';
import { HistogramPlot } from './HistogramPlot';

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

describe('HistogramPlot', () => {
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

  it('draws the seven RGB combinations across five tone zones', async () => {
    const h = computeHistogram(makePixels([[40, 80, 120], [120, 150, 180], [200, 160, 100]]));
    await act(async () => root.render(<HistogramPlot h={h} />));

    const plot = div.querySelector('[data-testid="histogram"]')!;
    const filled = plot.querySelectorAll('path[data-rgb]');
    expect(Array.from(filled, (path) => path.getAttribute('data-rgb'))).toEqual(['r', 'g', 'b', 'rg', 'rb', 'gb', 'rgb']);
    expect(plot.querySelectorAll('path')).toHaveLength(7);
    for (const path of plot.querySelectorAll('.hist-channel')) {
      const d = path.getAttribute('d') ?? '';
      expect(d).toMatch(/ Z$/);
      const samples = Array.from(d.matchAll(/L[\d.]+ ([\d.]+)/g), (m) => Number(m[1]));
      expect(samples.length).toBeGreaterThan(50);
      expect(Math.min(...samples)).toBeLessThan(Math.max(...samples));
    }

    const dividers = Array.from(plot.querySelectorAll('line')).filter((line) => line.getAttribute('x1') === line.getAttribute('x2'));
    const width = Number(plot.getAttribute('width'));
    expect(dividers.map((line) => Number(line.getAttribute('x1')) / width)).toEqual([0.2, 0.4, 0.6, 0.8]);
    expect(div.querySelector('[data-testid="histogram-clip-low"]')).toBeNull();
    expect(div.querySelector('[data-testid="histogram-clip-high"]')).toBeNull();
  });

  it('uses the lowest participating channel as the height of each overlap', async () => {
    const h = {
      r: new Uint32Array(256).fill(100),
      g: new Uint32Array(256).fill(70),
      b: new Uint32Array(256).fill(50),
      y: new Uint32Array(256).fill(200),
    };
    // Synthetic flat bands isolate the area calculation from smoothing and clipping.
    await act(async () => root.render(<HistogramPlot h={h} />));
    const plot = div.querySelector('[data-testid="histogram"]')!;
    const baseline = Number(plot.getAttribute('height'));
    const height = (channels: string) => {
      const d = plot.querySelector(`[data-rgb="${channels}"]`)?.getAttribute('d') ?? '';
      return baseline - Number(d.match(/^M[\d.]+ ([\d.]+)/)?.[1]);
    };
    expect(height('r')).toBeCloseTo(68);
    expect(height('rg')).toBeCloseTo(0.7 * height('r'));
    for (const channels of ['rb', 'gb', 'rgb']) {
      expect(height(channels)).toBeCloseTo(0.5 * height('r'));
    }
  });

  it('shows clipping indicators and invokes onHide when the collapse button is clicked', async () => {
    const h = computeHistogram(makePixels([[0, 0, 0], [128, 128, 128], [255, 255, 255]]));
    const onHide = vi.fn();
    await act(async () => root.render(<HistogramPlot h={h} onHide={onHide} />));

    expect(div.querySelector('[data-testid="histogram-clip-low"]')).not.toBeNull();
    expect(div.querySelector('[data-testid="histogram-clip-high"]')).not.toBeNull();

    const btn = div.querySelector('[data-testid="histogram-hide"]') as HTMLButtonElement;
    expect(btn).not.toBeNull();
    await act(async () => {
      btn.click();
    });
    expect(onHide).toHaveBeenCalledTimes(1);
  });

  it('preserves peak symmetry when smoothing bins for a closed SVG area', () => {
    const bins = new Uint32Array(256);
    bins[128] = 100;
    const smooth = smoothBinsGaussian(bins, 3);
    expect(smooth[128]).toBeGreaterThan(smooth[127]!);
    expect(smooth[127]).toBeCloseTo(smooth[129]!, 6);
    const area = histogramAreaPath(smooth, 100, 216, 74);
    expect(area.startsWith('M0.0')).toBe(true);
    expect(area.endsWith('L216 74 L0 74 Z')).toBe(true);
  });

  it('colours highlight clipping wedges by active RGB channel combination even when luma is unclipped', async () => {
    const cases: Array<{ pixel: [number, number, number]; combo: string; label: string }> = [
      { pixel: [255, 120, 80], combo: 'r', label: 'R' },
      { pixel: [255, 255, 80], combo: 'rg', label: 'RG' },
      { pixel: [255, 255, 255], combo: 'rgb', label: 'RGB' },
    ];
    for (const c of cases) {
      const h = computeHistogram(makePixels([c.pixel, [120, 120, 120]]));
      await act(async () => root.render(<HistogramPlot h={h} />));
      const high = div.querySelector('[data-testid="histogram-clip-high"]');
      expect(high, c.combo).not.toBeNull();
      expect(high?.getAttribute('data-clip-channels')).toBe(c.combo);
      const title = high?.querySelector('title')?.textContent ?? '';
      expect(title).toContain(c.label);
      expect(title).toContain('50.0%');
    }
  });
});
