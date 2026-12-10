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

import { sessionStore, setParams } from '../state/session';
import { settingsStore } from '../state/settings';
import { setLanguage } from '../i18n';
import { RightRail } from './RightRail';

let root: Root;
let div: HTMLDivElement;

const toggle = () => div.querySelector('[data-testid=instant-card-toggle]') as HTMLElement | null;

beforeEach(async () => {
  vi.useFakeTimers();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  setLanguage('english');
  settingsStore.setState({ collapsedSections: {}, parametersTab: 'masks', sideUnit: 'mm', instantCardVisible: true,
    instantDevelopmentRun: 0, instantDevelopment: 1, instantGloss: 0.35, instantPaper: 'auto' });
  const sidecar = structuredClone(newSidecar());
  sidecar.params.filmStock = 'polaroid_600';
  sessionStore.setState({
    sidecar,
    selection: '/roll/a.ARW',
    engineSession: null,
    latitude: { reply: null, failure: null, refusal: null, session: null, frame: null, stamp: null },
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

it('offers the card switch only for instant stocks, and remembers the choice', async () => {
  expect(toggle()).not.toBeNull();
  expect(toggle()!.getAttribute('aria-checked')).toBe('true');
  const caption = () => div.querySelector('[data-testid=instant-caption-toggle]') as HTMLElement | null;
  const captionText = () => div.querySelector('[data-testid=instant-caption-text]') as HTMLInputElement | null;
  expect(caption()!.getAttribute('aria-checked')).toBe('true');
  expect(captionText()).not.toBeNull();
  expect(div.querySelector('[data-testid=instant-development]')).not.toBeNull();
  expect(div.querySelector('[data-testid=instant-gloss]')).not.toBeNull();
  expect(div.querySelector('[data-testid=instant-paper]')?.textContent).toContain('Stock White');
  await act(async () => (div.querySelector('[data-testid=instant-develop-again]') as HTMLButtonElement)
    .dispatchEvent(new MouseEvent('click', { bubbles: true })));
  expect(settingsStore.getState().instantDevelopmentRun).toBe(1);
  await act(async () => caption()!.dispatchEvent(new MouseEvent('click', { bubbles: true })));
  expect(sessionStore.getState().sidecar.instant?.captionEnabled).toBe(false);
  expect(settingsStore.getState().instantCaption).toBe(true);
  expect(captionText()).toBeNull();

  await act(async () => toggle()!.dispatchEvent(new MouseEvent('click', { bubbles: true })));
  expect(sessionStore.getState().sidecar.instant?.cardVisible).toBe(false);
  expect(settingsStore.getState().instantCardVisible).toBe(true);
  expect(toggle()!.getAttribute('aria-checked')).toBe('false');

  await act(async () => setParams((p) => ({ ...p, filmStock: 'kodak_portra_400' })));
  expect(toggle()).toBeNull();
});

it('disables the switch when the film is bypassed, because no card is drawn', async () => {
  await act(async () => sessionStore.setState((s) => ({ sidecar: { ...s.sidecar, noFilm: true } })));
  expect(toggle()).not.toBeNull();
  expect(toggle()!.getAttribute('aria-disabled')).toBe('true');
});
