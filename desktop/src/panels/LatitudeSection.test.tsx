// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { LatitudeReply } from '@shared/latitude';
import { setLanguage } from '../i18n';
import { LatitudePlot, chooseLatitudeTicks, computeBoundaryBadges } from './LatitudeSection';

function makeReply(overrides?: Partial<LatitudeReply>): LatitudeReply {
  const fractions = new Array<number>(64).fill(0);
  fractions[28] = 0.25;
  fractions[32] = 0.5;
  fractions[36] = 0.25;
  return {
    medium: {
      shadow_ev: -6.9,
      highlight_ev: 2.2,
      latitude_stops: 9.1,
      y_black: 0.01,
      y_white: 0.99,
      ramp_ev: [],
      ramp_y: [],
    },
    scene: {
      norm: 'y',
      samples: 1000,
      p0_1: -5,
      p1: -4,
      p50: 0,
      p99: 1.5,
      p99_9: 2,
      histogram: { lo_ev: -14, hi_ev: 15, fractions },
    },
    suggested: { highlight_pull_back: 0, shadow_pull_back: 0, margin_used: 0, valid: false },
    fit: {
      valid: true,
      issues: [],
      warnings: [],
      highlight: {
        on: false,
        pull_back: 0,
        minimum_pull_back: 0,
        scene_extreme_ev: 2,
        medium_boundary_ev: 2.2,
        landing_ev: 2,
        slope_at_extreme: 1,
      },
      shadow: {
        on: false,
        pull_back: 0,
        minimum_pull_back: 0,
        scene_extreme_ev: -5,
        medium_boundary_ev: -6.9,
        landing_ev: -5,
        slope_at_extreme: 1,
      },
    },
    ...overrides,
  };
}

describe('LatitudePlot helpers', () => {
  it('picks 4–7 non-overlapping round EV ticks for typical 30-stop ranges', () => {
    const wide = chooseLatitudeTicks(-14, 15);
    expect(wide).toEqual([-10, -5, 0, 5, 10]);

    const symmetric = chooseLatitudeTicks(-16, 16);
    expect(symmetric).toEqual([-10, -5, 0, 5, 10]);

    const narrow = chooseLatitudeTicks(-6, 6);
    expect(narrow).toEqual([-4, -2, 0, 2, 4]);
  });

  it('keeps boundary badges inside the plot frame and separated when boundaries are close', () => {
    const close = computeBoundaryBadges(130, 140, 276, 48);
    expect(close.hiBadgeX - (close.loBadgeX + 48)).toBeGreaterThanOrEqual(6);
    expect(close.loBadgeX).toBeGreaterThanOrEqual(4);
    expect(close.hiBadgeX + 48).toBeLessThanOrEqual(272);

    const edge = computeBoundaryBadges(2, 274, 276, 48);
    expect(edge.loBadgeX).toBe(4);
    expect(edge.hiBadgeX).toBe(276 - 48 - 4);
  });
});

describe('LatitudePlot rendering', () => {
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

  it('renders readable EV ticks, boundary badges, 3-column stats, and highlights clipped tails', async () => {
    const fractions = new Array<number>(64).fill(0);
    fractions[0] = 0.2;   // below -6.9 EV
    fractions[32] = 0.6;  // inside [-6.9, +2.2]
    fractions[63] = 0.2;  // above +2.2 EV
    const reply = makeReply({
      scene: {
        norm: 'y',
        samples: 1000,
        p0_1: -13,
        p1: -10,
        p50: 0,
        p99: 10,
        p99_9: 14,
        histogram: { lo_ev: -14, hi_ev: 15, fractions },
      },
    });

    await act(async () => root.render(<LatitudePlot reply={reply} />));

    const ticks = Array.from(div.querySelectorAll('.latitude-tick')).map((el) => el.textContent);
    expect(ticks).toEqual(['-10', '-5', '0', '+5', '+10']);

    const bounds = Array.from(div.querySelectorAll('.latitude-bound')).map((el) => el.textContent);
    expect(bounds).toEqual(['-6.9 EV', '+2.2 EV']);

    const stats = div.querySelectorAll('.latitude-stat');
    expect(stats).toHaveLength(3);
    expect(stats[0]!.classList.contains('is-clipped')).toBe(true);
    expect(stats[2]!.classList.contains('is-clipped')).toBe(true);
    expect(div.querySelector('.latitude-held')?.textContent).toContain('9.10');
  });

  it('renders an empty placeholder svg before a latitude reply arrives', async () => {
    await act(async () => root.render(<LatitudePlot reply={null} />));
    expect(div.querySelector('[data-testid=latitude-plot]')).not.toBeNull();
    expect(div.querySelectorAll('.latitude-tick')).toHaveLength(0);
  });
});
