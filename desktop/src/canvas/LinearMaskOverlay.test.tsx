// @vitest-environment jsdom
//
// The gradient handles are the WP-3C hot-path contract: pointer moves only move
// a local draft, and exactly one commit reaches the store when the pointer is
// released. The overlay is shared with print-side dodge/burn layers, so the same
// rule must hold for them.

import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createDodgeBurnLayer, createLocalAdjustment } from '@shared/localAdjust';
import type { MaskLayer } from '../state/masks';
import { LinearMaskOverlay } from './LinearMaskOverlay';

let root: Root;
let div: HTMLDivElement;
const onCommit = vi.fn();

function pointerEvent(type: string, clientX: number, clientY: number): PointerEvent {
  if (typeof PointerEvent !== 'undefined') {
    return new PointerEvent(type, { bubbles: true, cancelable: true, button: 0, pointerId: 1, clientX, clientY });
  }
  const ev = new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, clientX, clientY }) as unknown as PointerEvent;
  Object.defineProperty(ev, 'pointerId', { value: 1 });
  return ev;
}

async function mount(layer: MaskLayer = createLocalAdjustment('linear')) {
  await act(async () => {
    root.render(<LinearMaskOverlay layer={layer} left={0} top={0} width={400} height={300} onCommit={onCommit} />);
  });
  const svg = div.querySelector('[data-testid=linear-mask-overlay]') as SVGSVGElement;
  const rect = vi.fn(() => ({
    left: 0, top: 0, width: 400, height: 300, right: 400, bottom: 300, x: 0, y: 0, toJSON: () => ({}),
  }));
  svg.getBoundingClientRect = rect;
  return { svg, rect };
}

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  onCommit.mockClear();
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
});

afterEach(async () => {
  await act(async () => root.unmount());
  div.remove();
  vi.unstubAllGlobals();
});

it('draws a gradient with one commit on release and no store write while dragging', async () => {
  const { svg, rect } = await mount();

  await act(async () => {
    svg.dispatchEvent(pointerEvent('pointerdown', 100, 100));
    for (let i = 1; i <= 20; i += 1) svg.dispatchEvent(pointerEvent('pointermove', 100 + i * 10, 100 + i * 6));
  });

  // The rect is cached once per gesture and nothing is committed mid-drag.
  expect(rect).toHaveBeenCalledTimes(1);
  expect(onCommit).not.toHaveBeenCalled();

  await act(async () => {
    svg.dispatchEvent(pointerEvent('pointerup', 300, 220));
  });

  expect(onCommit).toHaveBeenCalledTimes(1);
  const gradient = onCommit.mock.calls[0]![0] as { x0: number; y0: number; x1: number; y1: number };
  expect(gradient.x0).toBeCloseTo(0.25, 5);
  expect(gradient.y0).toBeCloseTo(1 / 3, 5);
  expect(gradient.x1).toBeCloseTo(0.75, 5);
  expect(gradient.y1).toBeCloseTo(0.7333, 3);
});

it('keeps a click without movement to itself', async () => {
  const { svg } = await mount();
  await act(async () => {
    svg.dispatchEvent(pointerEvent('pointerdown', 200, 150));
    svg.dispatchEvent(pointerEvent('pointermove', 201, 150));
    svg.dispatchEvent(pointerEvent('pointerup', 200, 150));
  });
  // Under the 2 px threshold a press is a click, not a new gradient.
  expect(onCommit).not.toHaveBeenCalled();
});

it('edits a print-side dodge/burn layer through the same handles', async () => {
  const dodge = { ...createDodgeBurnLayer('linear'), id: 'dodge-linear', x0: 0.5, y0: 0, x1: 0.5, y1: 1, feather: 0.4 };
  const { svg } = await mount(dodge);
  await act(async () => {
    svg.dispatchEvent(pointerEvent('pointerdown', 100, 100));
    svg.dispatchEvent(pointerEvent('pointermove', 300, 200));
    svg.dispatchEvent(pointerEvent('pointerup', 300, 200));
  });
  expect(onCommit).toHaveBeenCalledTimes(1);
  // The overlay reports the gradient; Canvas routes it to `dodgeBurn` (state/masks).
  const gradient = onCommit.mock.calls[0]![0] as { x0: number; x1: number };
  expect(gradient.x0).toBeCloseTo(0.25, 5);
  expect(gradient.x1).toBeCloseTo(0.75, 5);
});
