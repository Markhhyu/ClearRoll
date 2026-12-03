import { describe, expect, it } from 'vitest';
import {
  VIEW_INITIAL, applyFitZoom, currentFitZoom, mergeView, resizeCanvas,
  setComparePosition, setDisplaySpace, type ViewSliceState,
} from './view';

function host() {
  let state: ViewSliceState = structuredClone(VIEW_INITIAL);
  return {
    get: () => state,
    set: (partial: Partial<ViewSliceState>) => { state = { ...state, ...partial }; },
  };
}

describe('view slice', () => {
  it('merges a partial view without dropping the rest', () => {
    const h = host();
    mergeView(h.set, h.get, { fit: false, zoom: 2 });
    expect(h.get().view).toEqual({ fit: false, zoom: 2, cx: 0.5, cy: 0.5 });
  });

  it('reports whether the canvas size changed', () => {
    const h = host();
    expect(resizeCanvas(h.set, h.get, 1, 1)).toBe(false);
    expect(resizeCanvas(h.set, h.get, 800, 600)).toBe(true);
    expect(h.get().canvasPx).toEqual({ width: 800, height: 600 });
  });

  it('clamps the compare position and remembers the fit zoom', () => {
    const h = host();
    setComparePosition(h.set, h.get, 1.4);
    expect(h.get().comparePosition).toBe(1);
    setComparePosition(h.set, h.get, -1);
    expect(h.get().comparePosition).toBe(0);
    applyFitZoom(h.set, h.get, 0.42);
    expect(h.get().fitZoom).toBe(0.42);
    expect(currentFitZoom).toBe(0.42);
  });

  it('stores the display space only when it changes', () => {
    const h = host();
    setDisplaySpace(h.set, h.get, 'display-p3');
    expect(h.get().displaySpace).toBe('display-p3');
    const before = h.get();
    setDisplaySpace(h.set, h.get, 'display-p3');
    expect(h.get()).toBe(before);
  });
});