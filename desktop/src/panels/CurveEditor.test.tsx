// @vitest-environment jsdom
import React, { act, Profiler } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ADJUSTMENTS_DEFAULT, type Adjustments, type Curve } from '@shared/adjustments';

const beginGestureMock = vi.fn();
const setAdjustmentsMock = vi.fn();

vi.mock('../state/session', () => ({
  beginGesture: (...args: unknown[]) => beginGestureMock(...args),
  setAdjustments: (...args: unknown[]) => setAdjustmentsMock(...args),
  shownAdjustments: () => ADJUSTMENTS_DEFAULT,
  useSession: (selector: (s: unknown) => unknown) => selector({}),
}));

vi.mock('../canvas/output', () => ({
  useHistogram: () => null,
}));

import { CurveEditor } from './CurveEditor';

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

describe('CurveEditor', () => {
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

  it('updates hover readout via DOM ref with zero React re-renders and cached bounding rect', async () => {
    const onRender = vi.fn();
    const curve: Curve = { points: [[0, 0], [1, 1]] };

    await act(async () => {
      root.render(
        <Profiler id="curve" onRender={onRender}>
          <CurveEditor channel="rgb" value={curve} onChange={vi.fn()} histogram={false} />
        </Profiler>,
      );
    });
    expect(onRender).toHaveBeenCalledTimes(1);

    const svg = div.querySelector('[data-testid=curve-editor]') as SVGSVGElement;
    const readout = div.querySelector('[data-testid=curve-readout]') as HTMLDivElement;
    const getRectSpy = vi.fn(() => ({
      left: 0, top: 0, width: 200, height: 200,
      right: 200, bottom: 200, x: 0, y: 0, toJSON: () => ({}),
    }));
    svg.getBoundingClientRect = getRectSpy;

    await act(async () => {
      for (let i = 1; i <= 30; i += 1) {
        svg.dispatchEvent(pointerEvent('pointermove', i * 4, 100));
      }
    });

    // Hovering 30 times must not trigger React re-renders or repeated layout reads.
    expect(onRender).toHaveBeenCalledTimes(1);
    expect(getRectSpy).toHaveBeenCalledTimes(1);
    expect(readout.textContent).toContain('153');
  });

  it('coalesces rapid drag moves via requestAnimationFrame and flushes on pointerup', async () => {
    const rafQueue: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
      rafQueue.push(cb);
      return rafQueue.length;
    });
    vi.stubGlobal('cancelAnimationFrame', vi.fn());

    const onChange = vi.fn();
    const curve: Curve = { points: [[0, 0], [0.5, 0.5], [1, 1]] };

    await act(async () => {
      root.render(<CurveEditor channel="rgb" value={curve} onChange={onChange} histogram={false} />);
    });

    const svg = div.querySelector('[data-testid=curve-editor]') as SVGSVGElement;
    svg.getBoundingClientRect = () => ({
      left: 0, top: 0, width: 200, height: 200,
      right: 200, bottom: 200, x: 0, y: 0, toJSON: () => ({}),
    });

    await act(async () => {
      svg.dispatchEvent(pointerEvent('pointerdown', 100, 100));
      for (let i = 1; i <= 20; i += 1) {
        svg.dispatchEvent(pointerEvent('pointermove', 100, 100 - i * 2));
      }
    });

    expect(beginGestureMock).toHaveBeenCalledTimes(1);
    // All 20 moves within one frame are queued behind a single rAF callback.
    expect(rafQueue).toHaveLength(1);
    expect(onChange).toHaveBeenCalledTimes(0);

    await act(async () => {
      svg.dispatchEvent(pointerEvent('pointerup', 100, 60));
    });

    expect(onChange).toHaveBeenCalledTimes(1);
    const updated = onChange.mock.calls[0]?.[0] as Curve;
    expect(updated.points[1]?.[1]).toBeCloseTo(0.7, 2);
  });

  it('clears the parametric slider record when the luma curve is edited by hand', async () => {
    await act(async () => {
      root.render(<CurveEditor channel="luma" histogram={false} />);
    });
    const svg = div.querySelector('[data-testid=curve-editor]') as SVGSVGElement;
    svg.getBoundingClientRect = () => ({
      left: 0, top: 0, width: 200, height: 200,
      right: 200, bottom: 200, x: 0, y: 0, toJSON: () => ({}),
    });

    await act(async () => {
      svg.dispatchEvent(pointerEvent('pointerdown', 100, 40));
    });

    expect(setAdjustmentsMock).toHaveBeenCalledTimes(1);
    const update = setAdjustmentsMock.mock.calls[0]?.[0] as (a: Adjustments) => Adjustments;
    const before: Adjustments = {
      ...ADJUSTMENTS_DEFAULT,
      curves: {
        ...ADJUSTMENTS_DEFAULT.curves,
        luma: { points: [[0, 0], [0.5, 0.9], [1, 1]] },
        parametric: { highlights: 60, lights: -10, darks: 0, shadows: 25 },
      },
    };
    const after = update(before);
    expect(after.curves.parametric).toEqual({ highlights: 0, lights: 0, darks: 0, shadows: 0 });
    // The manual edit itself is kept: clearing the record must not touch points.
    expect(after.curves.luma.points.length).toBe(3);
    expect(after.curves.luma.points[0]).toEqual([0, 0]);
    expect(after.curves.luma.points[2]).toEqual([1, 1]);
  });

  it('keeps the parametric record when another channel is edited', async () => {
    await act(async () => {
      root.render(<CurveEditor channel="rgb" histogram={false} />);
    });
    const svg = div.querySelector('[data-testid=curve-editor]') as SVGSVGElement;
    svg.getBoundingClientRect = () => ({
      left: 0, top: 0, width: 200, height: 200,
      right: 200, bottom: 200, x: 0, y: 0, toJSON: () => ({}),
    });

    await act(async () => {
      svg.dispatchEvent(pointerEvent('pointerdown', 100, 40));
    });

    const update = setAdjustmentsMock.mock.calls[0]?.[0] as (a: Adjustments) => Adjustments;
    const record = { highlights: 60, lights: -10, darks: 0, shadows: 25 };
    const after = update({
      ...ADJUSTMENTS_DEFAULT,
      curves: { ...ADJUSTMENTS_DEFAULT.curves, parametric: record },
    });
    expect(after.curves.parametric).toEqual(record);
  });
});
