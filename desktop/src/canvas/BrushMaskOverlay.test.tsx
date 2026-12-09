// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ADJUSTMENTS_DEFAULT, type Adjustments } from '@shared/adjustments';
import { createLocalAdjustment, type LocalAdjustment } from '@shared/localAdjust';

const beginGestureMock = vi.fn();
const setAdjustmentsMock = vi.fn();

vi.mock('../state/session', () => ({
  beginGesture: (...args: unknown[]) => beginGestureMock(...args),
  setAdjustments: (...args: unknown[]) => setAdjustmentsMock(...args),
}));

import { BrushMaskOverlay } from './BrushMaskOverlay';

let root: Root;
let div: HTMLDivElement;

function pointerEvent(type: string, clientX: number, clientY: number): PointerEvent {
  if (typeof PointerEvent !== 'undefined') {
    return new PointerEvent(type, { bubbles: true, cancelable: true, button: 0, pointerId: 1, clientX, clientY });
  }
  const ev = new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, clientX, clientY }) as unknown as PointerEvent;
  Object.defineProperty(ev, 'pointerId', { value: 1 });
  return ev;
}

describe('BrushMaskOverlay', () => {
  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('React', React);
    beginGestureMock.mockClear();
    setAdjustmentsMock.mockClear();
    div = document.createElement('div');
    document.body.append(div);
    root = createRoot(div);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    div.remove();
    vi.unstubAllGlobals();
  });

  it('paints with zero store mutations during pointermove, caches rect, and commits one decimated stroke on pointerup', async () => {
    const layer: LocalAdjustment = {
      ...createLocalAdjustment('brush'),
      id: 'brush-1',
      radius: 0.05,
      feather: 0.4,
      strokes: [],
    };

    await act(async () => {
      root.render(<BrushMaskOverlay layer={layer} left={0} top={0} width={400} height={300} />);
    });

    const overlay = div.querySelector('[data-testid=brush-overlay]') as HTMLDivElement;
    const cursor = div.querySelector('[data-testid=brush-cursor]') as HTMLDivElement;
    expect(overlay).not.toBeNull();
    expect(cursor).not.toBeNull();

    const getRectSpy = vi.fn(() => ({
      left: 0, top: 0, width: 400, height: 300,
      right: 400, bottom: 300, x: 0, y: 0, toJSON: () => ({}),
    }));
    overlay.getBoundingClientRect = getRectSpy;

    await act(async () => {
      overlay.dispatchEvent(pointerEvent('pointerdown', 40, 60));
      for (let i = 1; i <= 40; i += 1) {
        overlay.dispatchEvent(pointerEvent('pointermove', 40 + i, 60 + i * 0.5));
      }
    });

    // Zero React/Zustand store writes during the entire 40-move drag.
    expect(setAdjustmentsMock).toHaveBeenCalledTimes(0);
    expect(beginGestureMock).toHaveBeenCalledTimes(0);
    // Bounding rect was cached once on pointerdown, not re-read on every move.
    expect(getRectSpy).toHaveBeenCalledTimes(1);
    expect(cursor.style.transform).toContain('translate3d(');
    expect(cursor.style.opacity).toBe('1');

    await act(async () => {
      overlay.dispatchEvent(pointerEvent('pointerup', 80, 80));
    });

    expect(beginGestureMock).toHaveBeenCalledTimes(1);
    expect(setAdjustmentsMock).toHaveBeenCalledTimes(1);
    const [updater, opts] = setAdjustmentsMock.mock.calls[0] as [
      (a: Adjustments) => Adjustments,
      { full?: boolean },
    ];
    expect(opts).toEqual({ full: false });
    const next = updater({ ...ADJUSTMENTS_DEFAULT, local: [layer] });
    const strokes = next.local?.[0]?.strokes ?? [];
    expect(strokes).toHaveLength(1);
    const committed = strokes[0]!;
    // 40 1px steps decimated to far fewer vertices while preserving start & end.
    expect(committed.points.length).toBeGreaterThan(2);
    expect(committed.points.length).toBeLessThan(25);
    expect(committed.erase).toBeUndefined();
  });

  it('commits erase flag when brushErase is enabled', async () => {
    const layer: LocalAdjustment = {
      ...createLocalAdjustment('brush'),
      id: 'brush-erase',
      radius: 0.04,
      brushErase: true,
      strokes: [],
    };

    await act(async () => {
      root.render(<BrushMaskOverlay layer={layer} left={0} top={0} width={400} height={300} />);
    });

    const overlay = div.querySelector('[data-testid=brush-overlay]') as HTMLDivElement;
    overlay.getBoundingClientRect = () => ({
      left: 0, top: 0, width: 400, height: 300,
      right: 400, bottom: 300, x: 0, y: 0, toJSON: () => ({}),
    });

    await act(async () => {
      overlay.dispatchEvent(pointerEvent('pointerdown', 100, 100));
      overlay.dispatchEvent(pointerEvent('pointermove', 140, 100));
      overlay.dispatchEvent(pointerEvent('pointerup', 160, 100));
    });

    expect(setAdjustmentsMock).toHaveBeenCalledTimes(1);
    const [updater] = setAdjustmentsMock.mock.calls[0] as [(a: Adjustments) => Adjustments];
    const next = updater({ ...ADJUSTMENTS_DEFAULT, local: [layer] });
    expect(next.local?.[0]?.strokes?.[0]?.erase).toBe(true);
  });
});
