// @vitest-environment jsdom
//
// The Grade curve Section's parametric mode: default on, four zone sliders that
// derive `curves.luma.points` through the one shared generator, the point
// editor after a mode switch, and the same rAF coalescing every other Grade
// slider gets. The sliders are a *record* for that generator, not a second
// pixel path, so every assertion here is about the stored curve table.

import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  ADJUSTMENTS_DEFAULT,
  parametricLumaPoints,
  withParametricLuma,
  type Adjustments,
  type ParametricCurves,
} from '@shared/adjustments';
import { settingsStore } from '../../../state/settings';

const hot = vi.hoisted(() => ({
  adjustments: null as unknown as Adjustments,
  beginGesture: vi.fn(),
  commitAdjustments: vi.fn(),
  setAdjustments: vi.fn(),
  previewLinearAdjustment: vi.fn((): boolean => false),
  commitLinearAdjustment: vi.fn(),
}));

vi.mock('../../../state/session', () => ({
  beginGesture: hot.beginGesture,
  commitAdjustments: hot.commitAdjustments,
  setAdjustments: hot.setAdjustments,
  previewLinearAdjustment: hot.previewLinearAdjustment,
  commitLinearAdjustment: hot.commitLinearAdjustment,
  shownAdjustments: (s: { adjustments: Adjustments }) => s.adjustments,
  useSession: (sel: (s: { adjustments: Adjustments }) => unknown) => sel({ adjustments: hot.adjustments }),
}));

// The rest of the Grade tab needs a live host/session; the curve Section does not.
vi.mock('../../PresetSection', () => ({ PresetSection: () => null }));
vi.mock('./ColorBalanceSection', () => ({ ColorBalanceSection: () => null }));
vi.mock('./HslMixerSection', () => ({ HslMixerSection: () => null }));
vi.mock('../../../canvas/output', () => ({ useHistogram: () => null }));

import { CurveSection } from './GradeTab';

let root: Root;
let div: HTMLDivElement;

const NEUTRAL: ParametricCurves = { highlights: 0, lights: 0, darks: 0, shadows: 0 };

function pointerEvent(type: string, clientX: number, clientY: number): PointerEvent {
  if (typeof PointerEvent !== 'undefined') {
    return new PointerEvent(type, { bubbles: true, cancelable: true, button: 0, pointerId: 1, clientX, clientY });
  }
  const ev = new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, clientX, clientY }) as unknown as PointerEvent;
  Object.defineProperty(ev, 'pointerId', { value: 1 });
  return ev;
}

function rect() {
  return { left: 0, top: 0, width: 200, height: 200, right: 200, bottom: 200, x: 0, y: 0, toJSON: () => ({}) };
}

/** The nearest table sample: the stored curve is the 256-row shader table. */
function sampleAt(points: readonly (readonly [number, number])[], x: number): number {
  const i = Math.min(points.length - 1, Math.round(x * (points.length - 1)));
  return points[i]![1];
}

async function type(input: HTMLInputElement, value: string) {
  await act(async () => input.focus());
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

async function enter(input: HTMLInputElement) {
  await act(async () => input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })));
}

async function render() {
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
  await act(async () => root.render(<CurveSection />));
}

const $ = (selector: string) => div.querySelector(selector) as HTMLElement;
const all = (selector: string) => [...div.querySelectorAll(selector)] as HTMLElement[];

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  hot.adjustments = structuredClone(ADJUSTMENTS_DEFAULT);
  vi.clearAllMocks();
  hot.previewLinearAdjustment.mockReturnValue(false);
  settingsStore.setState({ collapsedSections: {} });
});

afterEach(async () => {
  await act(async () => root.unmount());
  div.remove();
  vi.unstubAllGlobals();
});

it('starts in parametric mode: neutral sliders, three zone guides, identity curve', async () => {
  await render();

  expect($('[data-testid=curve-mode-parametric]').getAttribute('aria-pressed')).toBe('true');
  expect($('[data-testid=curve-mode-points]').getAttribute('aria-pressed')).toBe('false');
  // Three guides split the plot into the four zones.
  expect(all('[data-testid=curve-guide]')).toHaveLength(3);
  // Parametric mode edits Luma alone: the channel picker waits for Points.
  expect(all('[data-testid=curve-channel]')).toHaveLength(0);
  for (const key of ['highlights', 'lights', 'darks', 'shadows']) {
    const slider = $(`[data-testid=param-${key}] [role=slider]`);
    expect(slider.getAttribute('aria-valuenow')).toBe('0');
  }

  // With no histogram in this harness the curve path is the only one, and a
  // neutral record draws y = x: every sample satisfies x + y = 200 in the plot.
  const d = $('[data-testid=curve-editor] path').getAttribute('d')!;
  const samples = [...d.matchAll(/(-?[\d.]+) (-?[\d.]+)/g)].map((m) => [Number(m[1]), Number(m[2])] as const);
  expect(samples.length).toBeGreaterThan(2);
  for (const [x, y] of samples) expect(x + y).toBeCloseTo(200, 6);
  expect(hot.setAdjustments).not.toHaveBeenCalled();
});

it('a highlights commit writes the slider record and the deterministic luma table, through the throttled Grade door', async () => {
  await render();
  const field = $('[data-testid=param-highlights] input') as HTMLInputElement;
  await type(field, '60');
  await enter(field);

  // One gesture boundary, one edit, one commit: Ctrl+Z has one step to undo.
  expect(hot.beginGesture).toHaveBeenCalledTimes(1);
  expect(hot.commitLinearAdjustment).toHaveBeenCalledTimes(1);
  expect(hot.setAdjustments).toHaveBeenCalledTimes(1);
  const [update, opts] = hot.setAdjustments.mock.calls[0] as [(a: Adjustments) => Adjustments, { full?: boolean }];
  // The interaction frame stays at the visible canvas size, never the 4096 tier.
  expect(opts).toEqual({ full: false });

  const after = update(hot.adjustments);
  expect(after.curves.parametric).toEqual({ highlights: 60, lights: 0, darks: 0, shadows: 0 });
  expect(after.curves.luma.points).toEqual(parametricLumaPoints({ highlights: 60, lights: 0, darks: 0, shadows: 0 }));
  expect(after.curves.luma.points).toHaveLength(256);
  // The curve table moves, nothing else does.
  expect(after.curves.rgb).toEqual(ADJUSTMENTS_DEFAULT.curves.rgb);
  expect(after.exposure).toBe(hot.adjustments.exposure);

  // Three samples of the new shape: the fixed knots the generator places at
  // +60 highlights (x = 0.25 / 0.5 / 0.75).
  for (const [x, expected] of [[0.25, 0.259375], [0.5, 0.5375], [0.75, 0.834375]] as const) {
    expect(Math.abs(sampleAt(after.curves.luma.points, x) - expected)).toBeLessThan(0.005);
  }
  expect(after.curves.luma.points[0]).toEqual([0, 0]);
  expect(after.curves.luma.points[255]).toEqual([1, 1]);
});

it('switching to Points keeps the generated shape, and a manual point edit zeroes the record', async () => {
  hot.adjustments = withParametricLuma(structuredClone(ADJUSTMENTS_DEFAULT), { highlights: 60, lights: 0, darks: 0, shadows: 0 });
  await render();

  await act(async () => $('[data-testid=curve-mode-points]').click());
  // The mode is view state: switching alone writes nothing, so the curve stays.
  expect(hot.setAdjustments).not.toHaveBeenCalled();
  expect(all('[data-testid=curve-channel]')).toHaveLength(5);
  expect(all('[data-testid=curve-channel]').find((b) => b.dataset.channel === 'luma')?.getAttribute('aria-pressed')).toBe('true');
  expect(all('[data-testid=curve-guide]')).toHaveLength(0);
  expect(hot.adjustments.curves.luma.points).toHaveLength(256);

  const svg = $('[data-testid=curve-editor]') as unknown as SVGSVGElement;
  svg.getBoundingClientRect = rect;
  await act(async () => {
    svg.dispatchEvent(pointerEvent('pointerdown', 100, 40));
    svg.dispatchEvent(pointerEvent('pointerup', 100, 40));
  });

  expect(hot.setAdjustments).toHaveBeenCalledTimes(1);
  const update = hot.setAdjustments.mock.calls[0]![0] as (a: Adjustments) => Adjustments;
  const after = update(hot.adjustments);
  // A dragged luma point can no longer be described by the sliders, so their
  // record goes neutral; the edited points themselves are kept.
  expect(after.curves.parametric).toEqual(NEUTRAL);
  expect(after.curves.luma.points).toHaveLength(257);
  expect(after.curves.luma.points).not.toEqual(hot.adjustments.curves.luma.points);
});

it('coalesces a burst of scrub moves into at most one store write per frame', async () => {
  const rafQueue = new Map<number, FrameRequestCallback>();
  let nextRafId = 1;
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
    const id = nextRafId++;
    rafQueue.set(id, cb);
    return id;
  });
  vi.stubGlobal('cancelAnimationFrame', (id: number) => { rafQueue.delete(id); });

  await render();
  const track = $('[data-testid=param-highlights] .scrub') as HTMLDivElement;
  track.setPointerCapture = vi.fn();
  track.getBoundingClientRect = () => ({ left: 0, top: 0, width: 100, height: 20, right: 100, bottom: 20, x: 0, y: 0, toJSON: () => ({}) });

  await act(async () => {
    track.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0, clientX: 50, pointerId: 1 }));
  });
  expect(hot.setAdjustments).toHaveBeenCalledTimes(1);

  // Thirty raw pointermoves within one frame queue a single rAF and no writes.
  await act(async () => {
    for (let i = 1; i <= 30; i += 1) {
      track.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX: 50 + i, pointerId: 1 }));
    }
  });
  expect(rafQueue.size).toBe(1);
  expect(hot.setAdjustments).toHaveBeenCalledTimes(1);

  // Flushing that frame gives exactly one more write with the latest value.
  await act(async () => {
    for (const cb of [...rafQueue.values()]) cb(16);
  });
  expect(hot.setAdjustments).toHaveBeenCalledTimes(2);
  const update = hot.setAdjustments.mock.calls[1]![0] as (a: Adjustments) => Adjustments;
  const after = update(hot.adjustments);
  expect(after.curves.parametric.highlights).toBeGreaterThan(0);
  expect(after.curves.luma.points).toHaveLength(256);
});
