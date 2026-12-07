// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import { ALL_FEATURES } from '@shared/params';

vi.mock('../host/client', () => ({ HostCallError: class extends Error {}, host: () => ({}) }));
vi.mock('../platform', () => ({
  platform: () => ({ log: vi.fn(), sidecarSave: async () => '' }),
  baseName: (p: string) => p,
  dirName: (p: string) => p,
}));

import { sessionStore } from '../state/session';
import { settingsStore } from '../state/settings';
import { setLanguage } from '../i18n';
import { RightRail } from './RightRail';

let root: Root;
let div: HTMLDivElement;

beforeEach(async () => {
  vi.useFakeTimers();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  setLanguage('english');
  settingsStore.setState({ collapsedSections: {}, parametersTab: 'postDev', settingsPage: 'general' });
  sessionStore.setState({
    sidecar: structuredClone(newSidecar()),
    selection: null,
    engineSession: null,
    settingsOpen: false,
    packsAutoCheck: false,
    segmentationModelInstalled: false,
    gate: ALL_FEATURES,
    nativeSize: { width: 6, height: 4 },
    batchExporting: false,
    pair: null,
    pairInfo: null,
    undo: [],
    redo: [],
  });
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
  await act(async () => root.render(<RightRail />));
});

afterEach(async () => {
  await act(async () => root.unmount());
  div.remove();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('prompts to install the model pack when absent and opens Settings -> Packs', async () => {
  const btn = div.querySelector('[data-testid=local-install-model-pack]') as HTMLButtonElement | null;
  expect(btn).not.toBeNull();
  expect(btn!.textContent).toBe('Install model pack');

  await act(async () => btn!.click());
  expect(settingsStore.getState().settingsPage).toBe('packs');
  expect(sessionStore.getState().settingsOpen).toBe(true);
  expect(sessionStore.getState().packsAutoCheck).toBe(true);
});

it('hides the model pack prompt once an active model pack is installed', async () => {
  await act(async () => sessionStore.setState({ segmentationModelInstalled: true }));
  expect(div.querySelector('[data-testid=local-install-model-pack]')).toBeNull();
});
