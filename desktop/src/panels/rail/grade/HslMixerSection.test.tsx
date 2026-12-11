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
import { setLanguage } from '../../../i18n';
import { HslMixerSection } from './HslMixerSection';

let root: Root, div: HTMLDivElement;
const bands = () => [...div.querySelectorAll('[data-testid=hsl-band-select]')] as HTMLButtonElement[];
const band = (name: string) => div.querySelector(`[data-testid=hsl-band-select][data-band=${name}]`) as HTMLButtonElement;
const input = (testId: string) => div.querySelector(`[data-testid=${testId}] input`) as HTMLInputElement;
const hsl = () => sessionStore.getState().sidecar.adjustments.hsl;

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
const click = async (el: HTMLElement) => act(async () => el.dispatchEvent(new MouseEvent('click', { bubbles: true })));

beforeEach(async () => {
  vi.useFakeTimers(); vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true); vi.stubGlobal('React', React);
  setLanguage('english');
  settingsStore.setState({ collapsedSections: {}, parametersTab: 'postDev' });
  sessionStore.setState({
    sidecar: structuredClone(newSidecar()), selection: null, engineSession: null,
    gate: ALL_FEATURES, nativeSize: { width: 6, height: 4 }, batchExporting: false,
    pair: null, pairInfo: null, undo: [], redo: [],
  });
  div = document.createElement('div'); document.body.append(div); root = createRoot(div);
  await act(async () => root.render(<HslMixerSection />));
});
afterEach(async () => {
  await act(async () => root.unmount());
  div.remove(); vi.clearAllTimers(); vi.useRealTimers(); vi.unstubAllGlobals();
});

it('offers all eight hue bands and starts on a neutral red band', () => {
  expect(bands().map((b) => b.dataset.band)).toEqual(['red', 'orange', 'yellow', 'green', 'cyan', 'blue', 'purple', 'magenta']);
  expect(band('red').getAttribute('aria-pressed')).toBe('true');
  for (const id of ['hsl-hue', 'hsl-sat', 'hsl-lum']) expect(input(id).value).toBe('0');
});

it('writes one slider into the selected band only, at the contract index', async () => {
  await click(band('green'));
  expect(band('green').getAttribute('aria-pressed')).toBe('true');
  await type(input('hsl-sat'), '-100');
  await enter(input('hsl-sat'));
  expect(hsl().sat).toEqual([0, 0, 0, -100, 0, 0, 0, 0]);
  expect(hsl().hue).toEqual([0, 0, 0, 0, 0, 0, 0, 0]);
  expect(hsl().lum).toEqual([0, 0, 0, 0, 0, 0, 0, 0]);
  // The slider shows the band's stored value again after a round trip.
  await click(band('red'));
  expect(input('hsl-sat').value).toBe('0');
  await click(band('green'));
  expect(input('hsl-sat').value).toBe('\u2212100');

  // Hue and lightness are separate arrays; changing one band must not touch another.
  await click(band('blue'));
  await type(input('hsl-hue'), '40');
  await enter(input('hsl-hue'));
  await type(input('hsl-lum'), '-30');
  await enter(input('hsl-lum'));
  expect(hsl().hue).toEqual([0, 0, 0, 0, 0, 40, 0, 0]);
  expect(hsl().lum).toEqual([0, 0, 0, 0, 0, -30, 0, 0]);
  expect(hsl().sat).toEqual([0, 0, 0, -100, 0, 0, 0, 0]);
});

it('clamps a typed value to the wire range and the section reset returns to the bypass', async () => {
  await click(band('magenta'));
  await type(input('hsl-hue'), '250');
  await enter(input('hsl-hue'));
  expect(hsl().hue).toEqual([0, 0, 0, 0, 0, 0, 0, 100]);
  await click(div.querySelector('[data-section=hslMixer] .section-header button[title]') as HTMLElement);
  expect(hsl()).toEqual({ hue: [0, 0, 0, 0, 0, 0, 0, 0], sat: [0, 0, 0, 0, 0, 0, 0, 0], lum: [0, 0, 0, 0, 0, 0, 0, 0] });
});
