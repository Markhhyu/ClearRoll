// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ColorZone } from '@shared/adjustments';

const beginGestureMock = vi.fn();

vi.mock('../state/session', () => ({
  beginGesture: (...args: unknown[]) => beginGestureMock(...args),
}));

import { HUE_WEDGES, HUE_WHEEL_R, HueWheel } from './HueWheel';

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

function rect(width = 98, height = 98) {
  return () => ({
    left: 0, top: 0, width, height, right: width, bottom: height, x: 0, y: 0, toJSON: () => ({}),
  });
}

/** The knob group's translate() as `{ x, y }`. */
function knob(scope: HTMLElement, testId = 'hue-wheel') {
  const g = scope.querySelector(`[data-testid=${testId}-knob]`) as SVGGElement;
  const match = /translate\((-?[\d.]+) (-?[\d.]+)\)/.exec(g.getAttribute('transform') ?? '');
  return { x: Number(match?.[1]), y: Number(match?.[2]) };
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

  const zone: ColorZone = { hue: 0, saturation: 0, luminance: 0 };

  it('starts one undo gesture, caches rect, updates knob DOM immediately, and coalesces drag moves into rAF', async () => {
    const rafQueue: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
      rafQueue.push(cb);
      return rafQueue.length;
    });
    vi.stubGlobal('cancelAnimationFrame', vi.fn());

    const onChange = vi.fn();
    await act(async () => {
      root.render(<HueWheel zone={zone} label="Shadows colour wheel" onChange={onChange} />);
    });

    const svg = div.querySelector('[data-testid=hue-wheel]') as SVGSVGElement;
    const getRectSpy = vi.fn(rect());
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
    // Knob DOM position tracks the latest pointermove immediately (25 px right/up).
    const dragged = knob(div);
    expect(dragged.x).toBeCloseTo(25, 0);
    expect(dragged.y).toBeCloseTo(-25, 0);

    await act(async () => {
      svg.dispatchEvent(pointerEvent('pointerup', 74, 24, 0));
    });

    expect(onChange).toHaveBeenCalledTimes(2);
    expect(onChange.mock.calls[1]?.[1]).toBe(true);
  });

  it('resets hue and saturation on double-click inside the first click one undo boundary', async () => {
    const onChange = vi.fn();
    const onCommit = vi.fn();
    await act(async () => {
      root.render(
        <HueWheel zone={{ hue: 120, saturation: 0.5, luminance: 0.25 }} label="Midtones colour wheel" onChange={onChange} onCommit={onCommit} />,
      );
    });
    const svg = div.querySelector('[data-testid=hue-wheel]') as SVGSVGElement;
    svg.getBoundingClientRect = rect();

    await act(async () => {
      svg.dispatchEvent(pointerEvent('pointerdown', 70, 30));
      svg.dispatchEvent(pointerEvent('pointerup', 70, 30, 0));
      svg.dispatchEvent(pointerEvent('pointerdown', 70, 30));
      svg.dispatchEvent(pointerEvent('pointerup', 70, 30, 0));
      svg.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    });

    // Exactly one undo boundary for the whole double-click: the reset replaces
    // the click's edit, so Ctrl+Z returns to the value before it.
    expect(beginGestureMock).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenLastCalledWith({ hue: 0, saturation: 0 }, true);
    expect(knob(div)).toEqual({ x: 0, y: 0 });
    // The reset leaves luminance to the owner's patch merge.
    expect(onChange.mock.calls.at(-1)?.[0]).not.toHaveProperty('luminance');
  });

  it('still opens an undo boundary when a double-click arrives without pointer events', async () => {
    const onChange = vi.fn();
    await act(async () => {
      root.render(<HueWheel zone={zone} label="Highlights colour wheel" onChange={onChange} />);
    });
    await act(async () => {
      div.querySelector('svg')!.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    });
    expect(beginGestureMock).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenLastCalledWith({ hue: 0, saturation: 0 }, true);
  });

  it('gives every wheel its own fade gradient and draws the knob inside a dark outline', async () => {
    await act(async () => {
      root.render(
        <>
          <HueWheel zone={zone} label="Shadows colour wheel" testId="wheel-shadows" onChange={vi.fn()} />
          <HueWheel zone={zone} label="Midtones colour wheel" testId="wheel-midtones" onChange={vi.fn()} />
        </>,
      );
    });

    const shadows = div.querySelector('[data-testid=wheel-shadows]') as SVGSVGElement;
    const midtones = div.querySelector('[data-testid=wheel-midtones]') as SVGSVGElement;
    expect(shadows.getAttribute('role')).toBe('img');
    expect(shadows.getAttribute('aria-label')).toBe('Shadows colour wheel');
    expect(midtones.getAttribute('aria-label')).toBe('Midtones colour wheel');
    // 36 wedges on each wheel, from the one module-level geometry array.
    expect(shadows.querySelectorAll('path')).toHaveLength(HUE_WEDGES.length);
    expect(midtones.querySelectorAll('path')).toHaveLength(HUE_WEDGES.length);
    const gradientIds = [...div.querySelectorAll('radialGradient')].map((g) => g.id);
    expect(new Set(gradientIds).size).toBe(2);

    // The light core sits inside a dark ring; the ring is what the 3:1
    // contrast test measures against (see HueWheel.contrast.test.ts).
    const ring = shadows.querySelector('[data-testid=wheel-shadows-knob-outline]') as SVGCircleElement;
    const core = ring.nextElementSibling as SVGCircleElement;
    expect(ring.getAttribute('stroke')).toBe('var(--wheel-knob-outline)');
    expect(core.getAttribute('stroke')).toBe('var(--knob)');
    expect(ring.compareDocumentPosition(core) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(Number(ring.getAttribute('stroke-width'))).toBeGreaterThan(Number(core.getAttribute('stroke-width')));
    expect(Number(core.getAttribute('r')) + Number(core.getAttribute('stroke-width')) / 2)
      .toBeLessThan(Number(ring.getAttribute('r')) + Number(ring.getAttribute('stroke-width')) / 2);
  });

  it('writes only the wheel being dragged when three share the screen', async () => {
    const rafQueue: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
      rafQueue.push(cb);
      return rafQueue.length;
    });
    vi.stubGlobal('cancelAnimationFrame', vi.fn());

    const shadows = vi.fn();
    const midtones = vi.fn();
    const highlights = vi.fn();
    await act(async () => {
      root.render(
        <>
          <HueWheel zone={zone} label="Shadows colour wheel" testId="wheel-shadows" onChange={shadows} />
          <HueWheel zone={zone} label="Midtones colour wheel" testId="wheel-midtones" onChange={midtones} />
          <HueWheel zone={zone} label="Highlights colour wheel" testId="wheel-highlights" onChange={highlights} />
        </>,
      );
    });

    const svg = div.querySelector('[data-testid=wheel-shadows]') as SVGSVGElement;
    svg.getBoundingClientRect = rect();
    await act(async () => {
      svg.dispatchEvent(pointerEvent('pointerdown', 70, 40));
      for (let i = 0; i < 30; i += 1) svg.dispatchEvent(pointerEvent('pointermove', 60 + i, 30 + i));
    });

    // 30 moves, one rAF for the dragged wheel, zero work for the other two.
    expect(rafQueue).toHaveLength(1);
    expect(shadows).toHaveBeenCalledTimes(1);
    expect(midtones).not.toHaveBeenCalled();
    expect(highlights).not.toHaveBeenCalled();
    expect(knob(div, 'wheel-midtones')).toEqual({ x: 0, y: 0 });
    expect(knob(div, 'wheel-highlights')).toEqual({ x: 0, y: 0 });
    // The wheels are 78 px wide, so all three fit one default rail row.
    expect(HUE_WHEEL_R * 2 + 6).toBe(78);
  });
});
