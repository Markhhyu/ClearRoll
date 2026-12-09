// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ColorZone } from '@shared/adjustments';

const beginGestureMock = vi.fn();

vi.mock('../state/session', () => ({
  beginGesture: (...args: unknown[]) => beginGestureMock(...args),
}));

import { HueWheel } from './HueWheel';

let root: Root;
let div: HTMLDivElement;

function pointerEvent(type: string, clientX: number, clientY: number, buttons = 1): PointerEvent {
  if (typeof PointerEvent !== 'undefined') {
    return new PointerEvent(type, { bubbles: true, cancelable: true, button: 0, buttons, pointerId: 1, clientX, clientY });
  }
  const ev = new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, buttons, clientX, clientY }) as unknown as PointerEvent;
  Object.defineProperty(ev, 'pointerId', { value: 1 });
  return ev;
}

describe('HueWheel', () => {
  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('React', React);
    beginGestureMock.mockClear();
    div = document.createElement('div');
    document.body.append(div);
    root = createRoot(div);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    div.remove();
    vi.unstubAllGlobals();
  });

  it('starts one undo gesture, caches rect, updates knob DOM immediately, and coalesces drag moves into rAF', async () => {
    const rafQueue: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
      rafQueue.push(cb);
      return rafQueue.length;
    });
    vi.stubGlobal('cancelAnimationFrame', vi.fn());

    const onChange = vi.fn();
    const zone: ColorZone = { hue: 0, saturation: 0, luminance: 0 };

    await act(async () => {
      root.render(<HueWheel zone={zone} onChange={onChange} />);
    });

    const svg = div.querySelector('[data-testid=hue-wheel]') as SVGSVGElement;
    const knob = div.querySelector('[data-testid=hue-wheel-knob]') as SVGCircleElement;
    const getRectSpy = vi.fn(() => ({
      left: 0, top: 0, width: 98, height: 98,
      right: 98, bottom: 98, x: 0, y: 0, toJSON: () => ({}),
    }));
    svg.getBoundingClientRect = getRectSpy;

    await act(async () => {
      svg.dispatchEvent(pointerEvent('pointerdown', 72, 49));
      for (let i = 1; i <= 25; i += 1) {
        svg.dispatchEvent(pointerEvent('pointermove', 49 + i, 49 - i));
      }
    });

    expect(beginGestureMock).toHaveBeenCalledTimes(1);
    expect(getRectSpy).toHaveBeenCalledTimes(1);
    // Initial pointerdown committed once; all 25 subsequent moves are coalesced behind 1 rAF.
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(rafQueue).toHaveLength(1);
    // Knob DOM position tracks the latest pointermove immediately.
    expect(Number(knob.getAttribute('cx'))).toBeCloseTo(25, 0);
    expect(Number(knob.getAttribute('cy'))).toBeCloseTo(-25, 0);

    await act(async () => {
      svg.dispatchEvent(pointerEvent('pointerup', 74, 24, 0));
    });

    expect(onChange).toHaveBeenCalledTimes(2);
    expect(onChange.mock.calls[1]?.[1]).toBe(true);
  });
});
