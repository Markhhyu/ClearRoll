// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ADJUSTMENTS_DEFAULT, type Adjustments } from '@shared/adjustments';
import { createDodgeBurnLayer, createLocalAdjustment, type DodgeBurnLayer, type LocalAdjustment } from '@shared/localAdjust';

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

  it('refines a subject mask using brushRadius/brushFeather independently of subject edge feather', async () => {
    const layer: LocalAdjustment = {
      ...createLocalAdjustment('subject'),
      id: 'subject-1',
      radius: 0.5,
      feather: 0.05,
      brushRadius: 0.06,
      brushFeather: 0.45,
      brushErase: true,
    };

    await act(async () => {
      root.render(<BrushMaskOverlay layer={layer} left={0} top={0} width={400} height={300} />);
    });

    const overlay = div.querySelector('[data-testid=brush-overlay]') as HTMLDivElement;
    const cursor = div.querySelector('[data-testid=brush-cursor]') as HTMLDivElement;
    // Cursor diameter uses brushRadius (0.06 * 400 * 2 = 48px), not legacy subject radius (0.5 -> 400px).
    expect(cursor.style.width).toBe('48px');
    overlay.getBoundingClientRect = () => ({
      left: 0, top: 0, width: 400, height: 300,
      right: 400, bottom: 300, x: 0, y: 0, toJSON: () => ({}),
    });

    await act(async () => {
      overlay.dispatchEvent(pointerEvent('pointerdown', 120, 120));
      for (let i = 1; i <= 15; i += 1) {
        overlay.dispatchEvent(pointerEvent('pointermove', 120 + i * 2, 120));
      }
    });
    expect(setAdjustmentsMock).toHaveBeenCalledTimes(0);

    await act(async () => {
      overlay.dispatchEvent(pointerEvent('pointerup', 160, 120));
    });

    expect(setAdjustmentsMock).toHaveBeenCalledTimes(1);
    const [updater] = setAdjustmentsMock.mock.calls[0] as [(a: Adjustments) => Adjustments];
    const next = updater({ ...ADJUSTMENTS_DEFAULT, local: [layer] });
    const committed = next.local?.[0]?.strokes?.[0];
    expect(committed).toBeDefined();
    expect(committed!.radius).toBe(0.06);
    expect(committed!.feather).toBe(0.45);
    expect(committed!.erase).toBe(true);
  });

  it('preserves ultra-fine 0.0005 brushRadius on committed subject refinement strokes', async () => {
    const layer: LocalAdjustment = {
      ...createLocalAdjustment('subject'),
      id: 'subject-fine',
      feather: 0.05,
      brushRadius: 0.0005,
      brushFeather: 0.3,
      brushErase: true,
    };

    await act(async () => {
      root.render(<BrushMaskOverlay layer={layer} left={0} top={0} width={4000} height={2667} />);
    });

    const overlay = div.querySelector('[data-testid=brush-overlay]') as HTMLDivElement;
    const cursor = div.querySelector('[data-testid=brush-cursor]') as HTMLDivElement;
    // 0.0005 * 4000 * 2 = 4px fine cursor even when zoomed in on a 4000px image.
    expect(cursor.style.width).toBe('4px');
    overlay.getBoundingClientRect = () => ({
      left: 0, top: 0, width: 4000, height: 2667,
      right: 4000, bottom: 2667, x: 0, y: 0, toJSON: () => ({}),
    });
    await act(async () => {
      overlay.dispatchEvent(pointerEvent('pointerdown', 1000, 1000));
      overlay.dispatchEvent(pointerEvent('pointerup', 1010, 1000));
    });
    const [updater] = setAdjustmentsMock.mock.calls[0] as [(a: Adjustments) => Adjustments];
    const next = updater({ ...ADJUSTMENTS_DEFAULT, local: [layer] });
    expect(next.local?.[0]?.strokes?.[0]?.radius).toBe(0.0005);
  });

  it('bounds the 2D backing canvas to the visible viewport at 400% zoom instead of allocating full image pixels', async () => {
    const layer: LocalAdjustment = {
      ...createLocalAdjustment('brush'),
      id: 'brush-zoomed',
      radius: 0.01,
      strokes: [],
    };
    const prevDpr = window.devicePixelRatio;
    Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 2 });
    const ctxStub = {
      setTransform: vi.fn(),
      clearRect: vi.fn(),
      save: vi.fn(),
      restore: vi.fn(),
      beginPath: vi.fn(),
      arc: vi.fn(),
      fill: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: vi.fn(),
    };
    const origGetContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = vi.fn(() => ctxStub as unknown as CanvasRenderingContext2D) as unknown as typeof origGetContext;
    try {
      await act(async () => {
        root.render(
          <BrushMaskOverlay
            layer={layer}
            left={-9000}
            top={-6000}
            width={24000}
            height={16000}
            viewportWidth={1200}
            viewportHeight={800}
          />,
        );
      });
      const canvas = div.querySelector('[data-testid=brush-canvas]') as HTMLCanvasElement;
      expect(canvas).not.toBeNull();
      // Viewport is 1200x800 @ dpr=2 -> 2400x1600 (NOT 48000x32000).
      expect(canvas.width).toBe(2400);
      expect(canvas.height).toBe(1600);
      expect(canvas.style.left).toBe('9000px');
      expect(canvas.style.top).toBe('6000px');
      expect(canvas.style.width).toBe('1200px');
      expect(canvas.style.height).toBe('800px');
    } finally {
      HTMLCanvasElement.prototype.getContext = origGetContext;
      Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: prevDpr });
    }
  });

  it('paints a print-side dodge/burn brush layer into its own list and honours the session erase mode', async () => {
    const layer: DodgeBurnLayer = {
      ...createDodgeBurnLayer('brush'),
      id: 'dodge-brush',
      radius: 0.04,
      feather: 0.5,
      ev: 2,
      strokes: [],
    };

    await act(async () => {
      // A dodge/burn layer stores no `brushErase`; Canvas passes the panel's
      // Add/Subtract mode instead.
      root.render(<BrushMaskOverlay layer={layer} target="dodgeBurn" erase left={0} top={0} width={400} height={300} />);
    });

    const overlay = div.querySelector('[data-testid=brush-overlay]') as HTMLDivElement;
    const cursor = div.querySelector('[data-testid=brush-cursor]') as HTMLDivElement;
    expect(cursor.style.borderStyle).toBe('dashed');
    overlay.getBoundingClientRect = () => ({
      left: 0, top: 0, width: 400, height: 300,
      right: 400, bottom: 300, x: 0, y: 0, toJSON: () => ({}),
    });

    await act(async () => {
      overlay.dispatchEvent(pointerEvent('pointerdown', 100, 100));
      for (let i = 1; i <= 10; i += 1) overlay.dispatchEvent(pointerEvent('pointermove', 100 + i * 4, 100));
    });
    expect(setAdjustmentsMock).toHaveBeenCalledTimes(0);

    await act(async () => {
      overlay.dispatchEvent(pointerEvent('pointerup', 140, 100));
    });

    expect(beginGestureMock).toHaveBeenCalledTimes(1);
    expect(setAdjustmentsMock).toHaveBeenCalledTimes(1);
    const [updater, opts] = setAdjustmentsMock.mock.calls[0] as [
      (a: Adjustments) => Adjustments,
      { full?: boolean },
    ];
    expect(opts).toEqual({ full: false });
    const next = updater({ ...ADJUSTMENTS_DEFAULT, local: [], dodgeBurn: [layer] });
    // The stroke landed on the print-side layer, the local grades stayed empty,
    // and the mode came from the session, not from the layer.
    expect(next.local).toEqual([]);
    const strokes = next.dodgeBurn?.[0]?.strokes ?? [];
    expect(strokes).toHaveLength(1);
    expect(strokes[0]!.erase).toBe(true);
    expect(next.dodgeBurn?.[0]?.ev).toBe(2);
  });
});
