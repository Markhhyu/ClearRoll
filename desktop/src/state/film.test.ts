import { describe, expect, it } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import type { HalfFramePair, PairSide } from '@shared/pair';
import { cameraParams, enlargerParams, pairFocus, shownAdjustments } from './film';

const sidecar = newSidecar();
const hole = (over: Record<string, unknown> = {}) => ({
  path: '/pair/a.ARW', decode: sidecar.decode, adjustments: sidecar.adjustments,
  exposureEV: 0, exposureBaselineEV: 0, autoExposure: false, ...over,
});
const pair = (left: unknown, right: unknown = null) => ({ left, right, onStrip: true }) as unknown as HalfFramePair;

const frame = (over: Partial<{ pair: HalfFramePair | null; pairLayer: PairSide | 'film' }> = {}) => ({
  sidecar, pair: null, pairLayer: 'film' as const, ...over,
});

describe('film/camera read model', () => {
  it('reads the frame itself when there is no pair', () => {
    expect(cameraParams(frame())).toBe(sidecar.params);
    expect(enlargerParams(frame())).toBe(sidecar.params);
    expect(shownAdjustments(frame())).toBe(sidecar.adjustments);
    expect(pairFocus(frame())).toBeNull();
  });

  it('reads the focused hole exposure for the camera', () => {
    const s = frame({ pair: pair(hole({ exposureEV: 1.5, exposureBaselineEV: 0.5 })), pairLayer: 'left' });
    expect(cameraParams(s).exposureCompensationEV).toBe(1.5);
    expect(cameraParams(s).exposureBaselineEV).toBe(0.5);
  });

  it('follows the placement side for the film layer and falls back to a present hole', () => {
    const s = frame({ pair: pair(hole(), hole()) });
    expect(pairFocus(s)).toBe('left');
    expect(pairFocus({ ...s, sidecar: { ...s.sidecar, params: { ...s.sidecar.params, placementIsRight: true } } })).toBe('right');
    expect(pairFocus({ ...s, pair: pair(hole()) })).toBe('left');
  });

  it('reads a hole print for the enlarger and its adjustments for the panels', () => {
    const print = { brightnessStops: 1, yFilterShift: 0.2, mFilterShift: 0.1, preflashExposure: 0.01 };
    const s = frame({ pair: pair(hole({ print })), pairLayer: 'left' });
    const p = enlargerParams(s);
    expect(p.printBrightnessStops).toBe(1);
    expect(p.yFilterShift).toBe(0.2);
    expect(shownAdjustments(s)).toBe(sidecar.adjustments);
  });
});