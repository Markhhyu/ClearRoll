// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import { ALL_FEATURES } from '@shared/params';
import type { HelloResult } from '@shared/protocol';
vi.mock('../host/client', () => ({ HostCallError: class extends Error {}, host: () => ({}) }));
vi.mock('../platform', () => ({ platform: () => ({ log: vi.fn(), sidecarSave: async () => '' }),
  baseName: (p: string) => p, dirName: (p: string) => p }));
import { sessionStore } from '../state/session';
import { settingsStore } from '../state/settings';
import { setLanguage } from '../i18n';
import { RightRail } from './RightRail';

let root: Root, div: HTMLDivElement;
const reason = () => div.querySelector('[data-testid=lens-profile]')?.textContent;
const toggle = (testId: string) => div.querySelector(`[data-testid=${testId}]`) as HTMLElement | null;
const click = async (testId: string) => {
  await act(async () => toggle(testId)!.dispatchEvent(new MouseEvent('click', { bubbles: true })));
};
const type = async (testId: string, text: string) => {
  const input = toggle(testId) as HTMLInputElement;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, text);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  return input;
};
const enter = async (input: HTMLInputElement) => {
  await act(async () => input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })));
};
const decode = () => sessionStore.getState().sidecar.decode;
const matched = {
  model: 'ILCE-7M4',
  lens: 'FE 50mm F2.5 G',
  focal_mm: 50,
  aperture: 2.5,
  lens_correction: { available: true, applied: false, profile: 'Sony FE 50mm f/2.5 G',
    distortion: true, tca: true, vignetting: false, scale: 1.01 },
};
async function mount(language: 'english' | 'simplifiedChinese') {
  setLanguage(language);
  div = document.createElement('div'); document.body.append(div); root = createRoot(div);
  await act(async () => root.render(<RightRail />));
}
beforeEach(() => {
  vi.useFakeTimers(); vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true); vi.stubGlobal('React', React);
  settingsStore.setState({ collapsedSections: {}, parametersTab: 'preDev' });
  sessionStore.setState({ sidecar: structuredClone(newSidecar()), selection: '/owned/a.ARW', engineSession: 's1',
    latitude: { reply: null, failure: null, refusal: null, session: null, frame: null, stamp: null },
    hello: { methods: ['redecode'] } as HelloResult, gate: ALL_FEATURES, nativeSize: { width: 6, height: 4 },
    frameKind: 'raw', batchExporting: false, redecoding: false, pair: null, pairInfo: null,
    metadata: { lens_correction: { available: false, applied: false, reason: 'camera profile was not matched uniquely',
      distortion: false, tca: false, vignetting: false, scale: 1 } } });
});
afterEach(async () => {
  await act(async () => root.unmount()); div.remove(); vi.clearAllTimers(); vi.useRealTimers(); vi.unstubAllGlobals();
  setLanguage('english');
});

it('shows the host’s lens reason as it is in English', async () => {
  await mount('english');
  expect(reason()).toBe('camera profile was not matched uniquely');
});

it('shows the host’s lens reason in Chinese when the interface is Chinese', async () => {
  await mount('simplifiedChinese');
  expect(reason()).toBe('没有唯一匹配到相机配置文件');
});

// WP-3I §6.3: the sub-switches are a subtraction from the master switch, and an
// absent sub-key must mean on, so clearing one writes no key at all.
it('switches distortion, TCA and vignetting independently and only under Lens Correction', async () => {
  await act(async () => sessionStore.setState({ metadata: matched }));
  await mount('english');
  expect(toggle('lens-effect-tca')!.getAttribute('aria-disabled')).toBe('true');
  expect(toggle('lens-effect-tca')!.getAttribute('title')).toBe('Turn Lens Correction on first.');

  await click('lens-correction');
  expect(decode().lensCorrection).toBe(true);
  expect(toggle('lens-effect-tca')!.getAttribute('aria-disabled')).not.toBe('true');
  expect(toggle('lens-effect-tca')!.getAttribute('aria-checked')).toBe('true');

  await click('lens-effect-tca');
  expect(decode().lensEffects).toEqual({ tca: false });
  expect(toggle('lens-effect-tca')!.getAttribute('aria-checked')).toBe('false');
  expect(toggle('lens-effect-distortion')!.getAttribute('aria-checked')).toBe('true');

  await click('lens-effect-tca');
  expect('lensEffects' in decode()).toBe(false);
  expect(decode().lensCorrection).toBe(true);
});

// WP-3I §2.3-1: two geometric corrections would stack, so the panel greys the other
// switch and names the reason; the host refuses the pair as well.
it('keeps Lens Correction and embedded lens opcodes exclusive', async () => {
  await act(async () => sessionStore.setState({ metadata: matched }));
  await mount('english');
  expect(toggle('lens-opcodes')!.getAttribute('aria-checked')).toBe('false');

  await click('lens-opcodes');
  expect(decode().lensOpcodes).toBe('apply');
  expect(toggle('lens-opcodes')!.getAttribute('aria-checked')).toBe('true');
  expect(toggle('lens-correction')!.getAttribute('aria-disabled')).toBe('true');
  const combination = toggle('lens-correction')!.getAttribute('title')!;
  expect(combination).toMatch(/cannot both be on/);

  await click('lens-opcodes');
  expect('lensOpcodes' in decode()).toBe(false);
  expect(toggle('lens-correction')!.getAttribute('aria-disabled')).not.toBe('true');

  await click('lens-correction');
  expect(decode().lensCorrection).toBe(true);
  expect(toggle('lens-opcodes')!.getAttribute('aria-disabled')).toBe('true');
  expect(toggle('lens-opcodes')!.getAttribute('title')).toBe(combination);
});

// WP-3I §6.2: the picker searches the names this frame and this session know, and a
// pick is one decode edit; clearing it writes no key so the host matches EXIF again.
it('searches and pins a manual lens and camera, then goes back to automatic matching', async () => {
  await act(async () => sessionStore.setState({ metadata: matched }));
  await mount('english');
  expect(toggle('lens-manual-profile')!.getAttribute('placeholder')).toBe('Search cameras and lenses');

  await type('lens-manual-profile', 'tamron');
  expect(div.querySelector('[data-testid=lens-manual-profile-options]')).toBeNull();
  const lensInput = await type('lens-manual-profile', 'fe 50');
  expect(div.querySelector('[data-testid=lens-manual-profile-options]')!.textContent).toContain('FE 50mm F2.5 G');
  await enter(lensInput);
  expect(decode().lensSelection).toEqual({ lens: 'FE 50mm F2.5 G' });
  expect(reason()).toContain('manual');
  expect(div.querySelector('[data-testid=lens-manual-profile-clear]')!.textContent).toContain('FE 50mm F2.5 G');

  await click('lens-manual-profile-clear');
  expect('lensSelection' in decode()).toBe(false);
  expect(reason()).not.toContain('manual');

  // A camera pinned before its lens waits in the field and lands with the lens pick.
  await enter(await type('lens-manual-camera', 'ILCE'));
  expect(div.querySelector('[data-testid=lens-manual-camera-clear]')!.textContent).toContain('ILCE-7M4');
  expect('lensSelection' in decode()).toBe(false);
  await enter(await type('lens-manual-profile', 'Sony FE'));
  expect(decode().lensSelection).toEqual({ camera: 'ILCE-7M4', lens: 'Sony FE 50mm f/2.5 G' });
});

it('keeps the manual pickers disabled when this host cannot re-decode', async () => {
  await act(async () => sessionStore.setState({ metadata: matched, hello: { methods: [] } as unknown as HelloResult }));
  await mount('english');
  expect((toggle('lens-manual-profile') as HTMLInputElement).disabled).toBe(true);
  expect((toggle('lens-opcodes') as HTMLElement).getAttribute('title'))
    .toBe('This engine host cannot change lens correction at decode (it has no `redecode`).');
});
