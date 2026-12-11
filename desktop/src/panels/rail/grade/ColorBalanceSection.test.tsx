// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import { newSidecar } from '@shared/sidecar';
vi.mock('../../../host/client', () => ({ HostCallError: class extends Error {}, host: () => ({}) }));
vi.mock('../../../platform', () => ({
  platform: () => ({ log: vi.fn(), sidecarSave: async () => '' }),
  baseName: (p: string) => p,
  dirName: (p: string) => p,
}));
import { sessionStore } from '../../../state/session';
import { settingsStore } from '../../../state/settings';
import { setLanguage, useI18n } from '../../../i18n';
import { ColorBalanceSection } from './ColorBalanceSection';

let root: Root, div: HTMLDivElement;
const cb = () => sessionStore.getState().sidecar.adjustments.colorBalance;
const undoSteps = () => sessionStore.getState().undo.length;
const panel = () => div.querySelector('[data-section=colorbalance]') as HTMLElement;
const input = (testId: string) => div.querySelector(`[data-testid=${testId}] input`) as HTMLInputElement;

/** The real rail re-renders on a language change; mirror that here. */
function Harness() {
  useI18n();
  return <ColorBalanceSection />;
}

async function type(field: HTMLInputElement, value: string) {
  await act(async () => field.focus());
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, value);
    field.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

async function enter(field: HTMLInputElement) {
  await act(async () => field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })));
}

const click = async (el: Element) => act(async () => el.dispatchEvent(new MouseEvent('click', { bubbles: true })));

function pointerEvent(type: string, clientX: number, clientY: number, buttons = 1): PointerEvent {
  if (typeof PointerEvent !== 'undefined') {
    return new PointerEvent(type, { bubbles: true, cancelable: true, button: 0, buttons, pointerId: 1, clientX, clientY });
  }
  const ev = new MouseEvent(type, { bubbles: true, cancelable: true, button: 0, buttons, clientX, clientY }) as unknown as PointerEvent;
  Object.defineProperty(ev, 'pointerId', { value: 1 });
  return ev;
}

beforeEach(async () => {
  vi.useFakeTimers();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  setLanguage('english');
  settingsStore.setState({ collapsedSections: {}, parametersTab: 'postDev' });
  sessionStore.setState({
    sidecar: structuredClone(newSidecar()), selection: null, engineSession: null,
    gate: ALL_FEATURES, nativeSize: { width: 6, height: 4 }, batchExporting: false,
    pair: null, pairInfo: null, undo: [], redo: [],
  });
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
  await act(async () => root.render(<Harness />));
});

afterEach(async () => {
  await act(async () => root.unmount());
  div.remove();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('shows the three tonal wheels together, each labelled, with the master as its own group', () => {
  const row = div.querySelector('[data-testid=color-balance-wheels]') as HTMLElement;
  expect(row.querySelectorAll('svg[role=img]')).toHaveLength(3);
  const names = ['Shadows', 'Midtones', 'Highlights'];
  for (const [i, zone] of (['shadows', 'midtones', 'highlights'] as const).entries()) {
    const wheel = row.querySelector(`[data-testid=wheel-${zone}]`) as SVGSVGElement;
    expect(wheel, zone).not.toBeNull();
    // A stable test id and a translated name that says how to reset it.
    expect(wheel.getAttribute('aria-label')).toContain(names[i]);
    expect(wheel.getAttribute('aria-label')).toContain('double-click');
  }
  // Master keeps its own group; it is not another wheel in the row.
  const master = div.querySelector('[data-testid=color-balance-master]') as HTMLElement;
  expect(master).not.toBeNull();
  expect(master.contains(row)).toBe(false);
  expect(row.contains(master)).toBe(false);

  // Six compact zone sliders (saturation + luminance per zone) and the balance.
  expect(div.querySelectorAll('[data-testid=color-balance-sliders] [role=slider]')).toHaveLength(6);
  expect(div.querySelector('[data-testid=wheel-balance] [role=slider]')).not.toBeNull();
});

it('re-labels the wheels and captions when the language changes', async () => {
  const shadows = div.querySelector('[data-testid=wheel-shadows]') as SVGSVGElement;
  expect(div.textContent).toContain('Shadows');
  expect(shadows.getAttribute('aria-label')).toContain('Shadows');

  await act(async () => { setLanguage('simplifiedChinese'); });
  await act(async () => { await Promise.resolve(); });
  expect(div.textContent).toContain('阴影');
  expect(div.textContent).toContain('中间调');
  expect(div.textContent).toContain('高光');
  expect(shadows.getAttribute('aria-label')).toContain('阴影');
});

it('a drag on the shadows wheel writes only shadows and starts one undo step', async () => {
  const before = cb();
  const svg = div.querySelector('[data-testid=wheel-shadows]') as SVGSVGElement;
  svg.getBoundingClientRect = () => ({
    left: 0, top: 0, width: 78, height: 78, right: 78, bottom: 78, x: 0, y: 0, toJSON: () => ({}),
  });
  await act(async () => {
    svg.dispatchEvent(pointerEvent('pointerdown', 57, 39));
    svg.dispatchEvent(pointerEvent('pointerup', 57, 39, 0));
  });

  expect(cb().shadows.hue).toBeCloseTo(0, 5);
  expect(cb().shadows.saturation).toBeCloseTo(0.5, 5);
  expect(cb().shadows.luminance).toBe(0);
  // The other zones keep their object identity, so their wheels can skip the
  // render; `balance` is a separate set of pixels and stays untouched.
  expect(cb().midtones).toBe(before.midtones);
  expect(cb().highlights).toBe(before.highlights);
  expect(cb().balance).toBe(0);
  expect(undoSteps()).toBe(1);
});

it('writes one zone slider into that zone only, at the wire range', async () => {
  await type(input('wheel-shadows-saturation'), '0.6');
  await enter(input('wheel-shadows-saturation'));
  expect(cb().shadows.saturation).toBe(0.6);
  expect(cb().shadows.hue).toBe(0);
  expect(cb().shadows.luminance).toBe(0);
  expect(cb().midtones.saturation).toBe(0);
  expect(cb().highlights.saturation).toBe(0);
  expect(cb().balance).toBe(0);
  expect(undoSteps()).toBe(1);

  await type(input('wheel-shadows-luminance'), '-0.25');
  await enter(input('wheel-shadows-luminance'));
  expect(cb().shadows.luminance).toBe(-0.25);
  expect(cb().shadows.saturation).toBe(0.6);
  expect(undoSteps()).toBe(2);

  // A typed value outside the wire range is clamped, not stored raw.
  await type(input('wheel-midtones-saturation'), '9');
  await enter(input('wheel-midtones-saturation'));
  expect(cb().midtones.saturation).toBe(1);
  expect(cb().shadows.saturation).toBe(0.6);
});

it('the balance slider writes the -100..100 scalar as its own undo step', async () => {
  await type(input('wheel-balance'), '40');
  await enter(input('wheel-balance'));
  expect(cb().balance).toBe(40);
  expect(cb().shadows).toEqual({ hue: 0, saturation: 0, luminance: 0 });
  expect(cb().midtones).toEqual({ hue: 0, saturation: 0, luminance: 0 });
  expect(cb().highlights).toEqual({ hue: 0, saturation: 0, luminance: 0 });
  expect(undoSteps()).toBe(1);

  await type(input('wheel-balance'), '250');
  await enter(input('wheel-balance'));
  expect(cb().balance).toBe(100);

  await type(input('wheel-balance'), '-40');
  await enter(input('wheel-balance'));
  expect(cb().balance).toBe(-40);
  expect(undoSteps()).toBe(3);
});

it('the master group keeps its own hue, saturation and luminance', async () => {
  await type(input('master-hue'), '90');
  await enter(input('master-hue'));
  await type(input('master-saturation'), '0.4');
  await enter(input('master-saturation'));
  expect(cb().master).toEqual({ hue: 90, saturation: 0.4, luminance: 0 });
  expect(cb().shadows).toEqual({ hue: 0, saturation: 0, luminance: 0 });
});

it('the section reset returns every zone and the balance to neutral', async () => {
  await type(input('wheel-shadows-saturation'), '0.6');
  await enter(input('wheel-shadows-saturation'));
  await type(input('wheel-balance'), '40');
  await enter(input('wheel-balance'));

  await click(panel().querySelector('.section-header button[title]')!);
  expect(cb()).toEqual({
    master: { hue: 0, saturation: 0, luminance: 0 },
    shadows: { hue: 0, saturation: 0, luminance: 0 },
    midtones: { hue: 0, saturation: 0, luminance: 0 },
    highlights: { hue: 0, saturation: 0, luminance: 0 },
    balance: 0,
  });
});
