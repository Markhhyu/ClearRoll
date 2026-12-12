// @vitest-environment jsdom
// The WP-3I colour-calibration rows of the negative/camera section: the dual-illuminant
// switch (design §2.1-1) and the camera profile with its two sources (§2.1-2 — a `.dcp`
// file, or the DNG's own embedded profile). The point of these cases is the "opt-in or
// nothing" rule: an absent sidecar key must stay absent, and a source this file cannot
// supply must be greyed with a reason rather than silently ignored.
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import { ALL_FEATURES } from '@shared/params';
import type { FileMetadata, HelloResult } from '@shared/protocol';
vi.mock('../../../host/client', () => ({ HostCallError: class extends Error {}, host: () => ({}) }));
vi.mock('../../../platform', () => ({
  platform: () => ({ log: vi.fn(), sidecarSave: async () => '', pickFiles: async () => ['/profiles/a7m4.dcp'] }),
  baseName: (p: string) => p.split(/[\\/]/).pop() ?? p,
}));
import { sessionStore } from '../../../state/session';
import { settingsStore } from '../../../state/settings';
import { setLanguage } from '../../../i18n';
import { RightRail } from '../../RightRail';

let root: Root, div: HTMLDivElement;
const row = (testId: string) => div.querySelector(`[data-testid=${testId}]`) as HTMLElement | null;
const decode = () => sessionStore.getState().sidecar.decode;
const caption = () => row('camera-profile-path')?.textContent ?? '';

const profileBlock = (present: boolean, applied = false, reason?: string) => ({
  requested: present, applied, source: 'embedded' as const, present,
  encoding_ignored_for_2_5d: false, weight_g: 0.42, white_point_k: 6504, ignored: [] as string[],
  ...(reason ? { reason } : {}),
});
const interpolatable: FileMetadata = {
  color_calibration: { requested: 'decoder', available: true, illuminant1_k: 2856, illuminant2_k: 6504,
    weight_g: 0.42, white_point: { temperature_k: 4980, tint: 3 } },
  profile: profileBlock(true),
};
const singleMatrix: FileMetadata = {
  color_calibration: { requested: 'decoder', available: false, illuminant1_k: 0, illuminant2_k: 0,
    weight_g: 0, white_point: { temperature_k: 0, tint: 0 },
    reason: 'this file has no second ColorMatrix' },
  profile: profileBlock(false, false, 'this file is not a DNG; no embedded camera profile'),
};

async function mount(metadata: FileMetadata | null, language: 'english' | 'simplifiedChinese' = 'english') {
  setLanguage(language);
  await act(async () => sessionStore.setState({ metadata }));
  div = document.createElement('div'); document.body.append(div); root = createRoot(div);
  await act(async () => root.render(<RightRail />));
}
const click = async (testId: string) => {
  await act(async () => row(testId)!.dispatchEvent(new MouseEvent('click', { bubbles: true })));
};

beforeEach(() => {
  vi.useFakeTimers(); vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true); vi.stubGlobal('React', React);
  settingsStore.setState({ collapsedSections: {}, parametersTab: 'preDev' });
  sessionStore.setState({ sidecar: structuredClone(newSidecar()), selection: '/owned/a.dng', engineSession: 's1',
    latitude: { reply: null, failure: null, refusal: null, session: null, frame: null, stamp: null },
    hello: { methods: ['redecode'] } as HelloResult, gate: ALL_FEATURES, nativeSize: { width: 6, height: 4 },
    frameKind: 'raw', batchExporting: false, redecoding: false, pair: null, pairInfo: null, metadata: {} });
});
afterEach(async () => {
  await act(async () => root.unmount()); div.remove(); vi.clearAllTimers(); vi.useRealTimers(); vi.unstubAllGlobals();
  setLanguage('english');
});

it('switches the dual-illuminant matrices on and writes no key when switched back off', async () => {
  await mount(interpolatable);
  expect(row('color-calibration')!.getAttribute('aria-checked')).toBe('false');
  expect(row('color-calibration')!.getAttribute('aria-disabled')).not.toBe('true');
  await click('color-calibration');
  expect(decode().colorCalibration).toBe('dng-dual');
  expect(row('color-calibration')!.getAttribute('aria-checked')).toBe('true');
  await click('color-calibration');
  expect('colorCalibration' in decode()).toBe(false);
});

it('greys the dual switch with the host reason when this file cannot be interpolated', async () => {
  await mount(singleMatrix);
  expect(row('color-calibration')!.getAttribute('aria-disabled')).toBe('true');
  expect(row('color-calibration')!.getAttribute('title')).toBe('this file has no second ColorMatrix');
  await click('color-calibration');
  expect('colorCalibration' in decode()).toBe(false);
});

it('explains a file the host did not describe at all, in the interface language', async () => {
  await mount(null, 'simplifiedChinese');
  expect(row('color-calibration')!.getAttribute('aria-disabled')).toBe('true');
  expect(row('color-calibration')!.getAttribute('title')).toContain('第二组 ColorMatrix');
});

it('chooses a .dcp profile with the app file dialog and clears it without a key', async () => {
  await mount(interpolatable);
  expect(caption()).toBe('No profile file');
  await click('camera-profile-choose');
  expect(decode().cameraProfile).toEqual({ source: 'file', path: '/profiles/a7m4.dcp' });
  expect(caption()).toBe('a7m4.dcp');
  expect(row('camera-profile-path')!.getAttribute('title')).toBe('/profiles/a7m4.dcp');
  await click('camera-profile-clear');
  expect('cameraProfile' in decode()).toBe(false);
  expect(caption()).toBe('No profile file');
});

// §2.1-2: the DNG's own profile is the second source, and it is one value with the file.
it('offers the embedded profile only for a file that carries one', async () => {
  await mount(interpolatable);
  expect(row('camera-profile-embedded')!.getAttribute('aria-disabled')).not.toBe('true');
  await click('camera-profile-embedded');
  expect(decode().cameraProfile).toEqual({ source: 'embedded' });
  expect(row('camera-profile-embedded')!.getAttribute('aria-checked')).toBe('true');
  expect(caption()).toBe('Embedded (DNG) profile');
  // Choosing a file replaces the embedded source; the switch follows the value.
  await click('camera-profile-choose');
  expect(decode().cameraProfile).toEqual({ source: 'file', path: '/profiles/a7m4.dcp' });
  expect(row('camera-profile-embedded')!.getAttribute('aria-checked')).toBe('false');
  // Switching the embedded source off clears the value without leaving a key.
  await click('camera-profile-embedded');
  expect(decode().cameraProfile).toEqual({ source: 'embedded' });
  await click('camera-profile-embedded');
  expect('cameraProfile' in decode()).toBe(false);
  expect(caption()).toBe('No profile file');
});

it('greys the embedded source with a translatable reason when the file has none', async () => {
  await mount(singleMatrix, 'simplifiedChinese');
  expect(row('camera-profile-embedded')!.getAttribute('aria-disabled')).toBe('true');
  expect(row('camera-profile-embedded')!.getAttribute('title')).toContain('没有内嵌的相机配置文件');
  await click('camera-profile-embedded');
  expect('cameraProfile' in decode()).toBe(false);
});

it('reports what the host did with the chosen profile', async () => {
  await act(async () => sessionStore.setState({ metadata: { ...interpolatable, profile: profileBlock(true, true) } }));
  div = document.createElement('div'); document.body.append(div); root = createRoot(div);
  await act(async () => root.render(<RightRail />));
  await click('camera-profile-choose');
  expect(caption()).toBe('a7m4.dcp · applied');
  const reason = 'this host cannot read .dcp files';
  await act(async () => sessionStore.setState({ metadata: { ...interpolatable,
    profile: profileBlock(false, false, reason) } }));
  expect(caption()).toBe(`a7m4.dcp · ${reason}`);
});

it('keeps all three controls disabled when this host cannot re-decode', async () => {
  await mount(interpolatable);
  await act(async () => sessionStore.setState({ hello: { methods: [] } as unknown as HelloResult }));
  expect(row('color-calibration')!.getAttribute('aria-disabled')).toBe('true');
  expect((row('camera-profile-choose') as HTMLButtonElement).disabled).toBe(true);
  expect(row('camera-profile-embedded')!.getAttribute('aria-disabled')).toBe('true');
});
