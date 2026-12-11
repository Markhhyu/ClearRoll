// @vitest-environment jsdom
//
// The hot-path guard for the three-way wheel row: editing one zone replaces
// only that zone's object, so the memoised `ToneWheel` re-renders for the edited
// zone alone. HueWheel itself is replaced by a counting stub here — its own
// per-frame coalescing is covered by HueWheel.test.tsx.

import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import { newSidecar } from '@shared/sidecar';

const hot = vi.hoisted(() => {
  const renders: Record<string, number> = {};
  return {
    renders,
    Wheel: (props: { testId?: string }) => {
      const id = props.testId ?? 'hue-wheel';
      renders[id] = (renders[id] ?? 0) + 1;
      return null;
    },
  };
});
vi.mock('../../HueWheel', () => ({ HueWheel: hot.Wheel }));
vi.mock('../../../host/client', () => ({ HostCallError: class extends Error {}, host: () => ({}) }));
vi.mock('../../../platform', () => ({
  platform: () => ({ log: vi.fn(), sidecarSave: async () => '' }),
  baseName: (p: string) => p,
  dirName: (p: string) => p,
}));
import { sessionStore } from '../../../state/session';
import { settingsStore } from '../../../state/settings';
import { ColorBalanceSection } from './ColorBalanceSection';

let root: Root, div: HTMLDivElement;
const renders = () => hot.renders;

function patchColorBalance(change: (colour: ReturnType<typeof cb>) => ReturnType<typeof cb>) {
  const s = sessionStore.getState();
  const a = s.sidecar.adjustments;
  act(() => {
    sessionStore.setState({ sidecar: { ...s.sidecar, adjustments: { ...a, colorBalance: change(a.colorBalance) } } });
  });
}
const cb = () => sessionStore.getState().sidecar.adjustments.colorBalance;

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  for (const key of Object.keys(hot.renders)) delete hot.renders[key];
  settingsStore.setState({ collapsedSections: {}, parametersTab: 'postDev' });
  sessionStore.setState({
    sidecar: structuredClone(newSidecar()), selection: null, engineSession: null,
    gate: ALL_FEATURES, nativeSize: { width: 6, height: 4 }, batchExporting: false,
    pair: null, pairInfo: null, undo: [], redo: [],
  });
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
  await act(async () => root.render(<ColorBalanceSection />));
});

afterEach(async () => {
  await act(async () => root.unmount());
  div.remove();
  vi.unstubAllGlobals();
});

it('re-renders only the edited zone wheel, never all three', () => {
  expect(renders()).toEqual({ 'wheel-shadows': 1, 'wheel-midtones': 1, 'wheel-highlights': 1 });

  patchColorBalance((colour) => ({ ...colour, shadows: { ...colour.shadows, saturation: 0.5 } }));
  expect(renders()).toEqual({ 'wheel-shadows': 2, 'wheel-midtones': 1, 'wheel-highlights': 1 });

  patchColorBalance((colour) => ({ ...colour, midtones: { ...colour.midtones, hue: 40 } }));
  expect(renders()).toEqual({ 'wheel-shadows': 2, 'wheel-midtones': 2, 'wheel-highlights': 1 });

  // Balance and master are not wheels in this row: changing them renders none.
  patchColorBalance((colour) => ({ ...colour, balance: 40 }));
  patchColorBalance((colour) => ({ ...colour, master: { ...colour.master, hue: 90 } }));
  expect(renders()).toEqual({ 'wheel-shadows': 2, 'wheel-midtones': 2, 'wheel-highlights': 1 });
});
