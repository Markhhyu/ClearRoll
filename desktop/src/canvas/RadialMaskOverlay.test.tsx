// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  createDodgeBurnLayer,
  createLocalAdjustment,
  type DodgeBurnLayer,
  type LocalAdjustment,
} from '@shared/localAdjust';

const setAdjustmentsMock = vi.fn();

vi.mock('../state/session', () => ({
  setAdjustments: (...args: unknown[]) => setAdjustmentsMock(...args),
}));

import { RadialMaskOverlay } from './RadialMaskOverlay';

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

describe('RadialMaskOverlay', () => {
  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    vi.stubGlobal('React', React);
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

  it('rotates via the dedicated handle and translates when dragging inside the ellipse', async () => {
    const layer: LocalAdjustment = {
      ...createLocalAdjustment('radial'),
      id: 'radial-1',
      cx: 0.5,
      cy: 0.5,
      radius: 0.25,
      radiusY: 0.15,
      feather: 0.5,
    };

    await act(async () => {
      root.render(<RadialMaskOverlay layer={layer} left={0} top={0} width={400} height={300} />);
    });

    const svg = div.querySelector('[data-testid=radial-mask-overlay]') as SVGSVGElement;
    expect(svg).not.toBeNull();
    svg.getBoundingClientRect = () => ({
      left: 0, top: 0, width: 400, height: 300, right: 400, bottom: 300, x: 0, y: 0, toJSON: () => ({}),
    });

    // All four cardinal handles + rotation handle exist.
    expect(svg.querySelectorAll('[data-action="width"]').length).toBeGreaterThanOrEqual(2);
    expect(svg.querySelectorAll('[data-action="height"]').length).toBeGreaterThanOrEqual(2);
    const rotateHandle = svg.querySelector('[data-testid=radial-rotate-handle]') as SVGCircleElement;
    expect(rotateHandle).not.toBeNull();

    // Drag rotation handle from top (200, 81) to right (269, 150) => +90 deg clockwise.
    await act(async () => {
      rotateHandle.dispatchEvent(pointerEvent('pointerdown', 200, 81));
      svg.dispatchEvent(pointerEvent('pointermove', 269, 150));
      svg.dispatchEvent(pointerEvent('pointerup', 269, 150));
    });

    expect(setAdjustmentsMock).toHaveBeenCalledTimes(1);
    const rotUpdater = setAdjustmentsMock.mock.calls[0]![0] as (a: { local: LocalAdjustment[] }) => { local: LocalAdjustment[] };
    const rotated = rotUpdater({ local: [layer] }).local[0]!;
    expect(rotated.angle).toBe(90);

    // Drag interior move ellipse by (+40px, +30px) => (+0.1, +0.1) in normalized coords.
    const moveEllipse = svg.querySelector('ellipse[data-action="move"]') as SVGEllipseElement;
    expect(moveEllipse).not.toBeNull();
    await act(async () => {
      moveEllipse.dispatchEvent(pointerEvent('pointerdown', 210, 155));
      svg.dispatchEvent(pointerEvent('pointermove', 250, 185));
      svg.dispatchEvent(pointerEvent('pointerup', 250, 185));
    });

    expect(setAdjustmentsMock).toHaveBeenCalledTimes(2);
    const moveUpdater = setAdjustmentsMock.mock.calls[1]![0] as (a: { local: LocalAdjustment[] }) => { local: LocalAdjustment[] };
    const moved = moveUpdater({ local: [layer] }).local[0]!;
    expect(moved.cx).toBeCloseTo(0.6, 5);
    expect(moved.cy).toBeCloseTo(0.6, 5);
    expect(moved.radius).toBe(0.25);
    expect(moved.radiusY).toBe(0.15);
  });

  it('writes a print-side dodge/burn layer into its own list, never into the local grades', async () => {
    const layer: DodgeBurnLayer = {
      ...createDodgeBurnLayer('radial'),
      id: 'dodge-radial',
      cx: 0.5,
      cy: 0.5,
      radius: 0.25,
      radiusY: 0.15,
      ev: 2,
    };

    await act(async () => {
      root.render(<RadialMaskOverlay layer={layer} target="dodgeBurn" left={0} top={0} width={400} height={300} />);
    });

    const svg = div.querySelector('[data-testid=radial-mask-overlay]') as SVGSVGElement;
    svg.getBoundingClientRect = () => ({
      left: 0, top: 0, width: 400, height: 300, right: 400, bottom: 300, x: 0, y: 0, toJSON: () => ({}),
    });
    const moveEllipse = svg.querySelector('ellipse[data-action="move"]') as SVGEllipseElement;
    await act(async () => {
      moveEllipse.dispatchEvent(pointerEvent('pointerdown', 210, 155));
      svg.dispatchEvent(pointerEvent('pointermove', 250, 185));
      svg.dispatchEvent(pointerEvent('pointerup', 250, 185));
    });

    expect(setAdjustmentsMock).toHaveBeenCalledTimes(1);
    const updater = setAdjustmentsMock.mock.calls[0]![0] as (a: {
      local: LocalAdjustment[]; dodgeBurn: DodgeBurnLayer[];
    }) => { local: LocalAdjustment[]; dodgeBurn: DodgeBurnLayer[] };
    const next = updater({ local: [], dodgeBurn: [layer] });
    // The dodge/burn layer moved; the local grade list stayed empty.
    expect(next.local).toEqual([]);
    expect(next.dodgeBurn[0]).toMatchObject({ id: 'dodge-radial', ev: 2 });
    expect(next.dodgeBurn[0]!.cx).toBeCloseTo(0.6, 5);
    expect(next.dodgeBurn[0]!.cy).toBeCloseTo(0.6, 5);
    expect(next.dodgeBurn[0]!.radius).toBe(0.25);
  });
});
