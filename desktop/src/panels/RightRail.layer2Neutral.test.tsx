// @vitest-environment jsdom
// Layer 2's white-balance eyedropper in the Grade rail: the button is gated by
// the host's `sample_linear_print` and the photograph's process version, and a
// solved sample lands as one undoable `temperature`/`tint` write. The host port
// is stubbed so the sample — not the mock host's canvas — is the input.
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { newSidecar } from '@shared/sidecar';
import { ALL_FEATURES } from '@shared/params';
import type { HelloResult, SampleLinearPrintResult } from '@shared/protocol';

const sample = (rgb: [number, number, number]): SampleLinearPrintResult =>
  ({ rgb, width: 6, height: 4, radius: 2 });

const host = vi.hoisted(() => ({
  sampleLinearPrint: vi.fn(),
}));
vi.mock('../ports/host', () => ({ HostCallError: class extends Error {}, hostPort: () => host }));
vi.mock('../platform', () => ({ platform: () => ({ log: vi.fn(), sidecarSave: async () => '' }),
  baseName: (p: string) => p, dirName: (p: string) => p }));
import { pickLayer2NeutralAt, sessionStore } from '../state/session';
import { resetUndoCoalescing } from '../state/history';
import { settingsStore } from '../state/settings';
import { setLanguage } from '../i18n';
import { RightRail } from './RightRail';

let root: Root, div: HTMLDivElement;

const button = () => div.querySelector('[data-testid=layer2-neutral-pick]') as HTMLButtonElement;
const state = () => sessionStore.getState();
const adjustments = () => state().sidecar.adjustments;
const click = async () => act(async () => { button().dispatchEvent(new MouseEvent('click', { bubbles: true })); });

function hello(methods: string[]): HelloResult {
  return { methods, process_versions: [1, 2] } as HelloResult;
}

function pv2Frame(methods = ['sample_linear_print']) {
  return {
    sidecar: { ...structuredClone(newSidecar()), processVersion: 2 as const },
    selection: '/owned/a.ARW', engineSession: 's1', frameKind: 'raw' as const,
    hello: hello(methods), gate: ALL_FEATURES, nativeSize: { width: 6, height: 4 },
    pair: null, pairInfo: null, batchExporting: false, redecoding: false, developing: false,
    undo: [], redo: [], tool: 'select' as const, status: '',
    latitude: { reply: null, failure: null, refusal: null, session: null, frame: null, stamp: null },
  };
}

beforeEach(async () => {
  vi.useFakeTimers();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  setLanguage('english');
  settingsStore.setState({ collapsedSections: {}, parametersTab: 'postDev' });
  host.sampleLinearPrint.mockReset();
  host.sampleLinearPrint.mockImplementation(async () => sample([0.5, 0.6, 0.7]));
  sessionStore.setState(pv2Frame());
  // A pick is a discrete edit: the first push must not fall inside the
  // coalescing window opened by the previous gesture (or by page load).
  resetUndoCoalescing(-Infinity);
  div = document.createElement('div'); document.body.append(div); root = createRoot(div);
  await act(async () => root.render(<RightRail />));
});
afterEach(async () => {
  await act(async () => root.unmount());
  div.remove(); vi.clearAllTimers(); vi.useRealTimers(); vi.unstubAllGlobals();
});

it('enables the picker on a PV2 frame the host can sample', () => {
  const pick = button();
  expect(pick.disabled).toBe(false);
  expect(pick.title).toBe('');
  expect(pick.textContent).toBe('Pick a neutral colour');
});

it('disables the picker with a tooltip for a process version 1 photograph', async () => {
  await act(async () => sessionStore.setState({ sidecar: { ...state().sidecar, processVersion: 1 } }));
  expect(button().disabled).toBe(true);
  expect(button().title).toContain('process version 2');

  await act(async () => sessionStore.setState({ sidecar: { ...state().sidecar, processVersion: 2 } }));
  expect(button().disabled).toBe(false);
});

it('disables the picker with a tooltip when the engine cannot sample the print', async () => {
  await act(async () => sessionStore.setState({ hello: hello(['render_view', 'redecode']) }));
  expect(button().disabled).toBe(true);
  expect(button().title).toContain('cannot sample the linear print');
});

it('enters the pick mode and writes the solved white balance in one undo step', async () => {
  await click();
  expect(state().tool).toBe('layer2-neutral');
  expect(button().getAttribute('aria-pressed')).toBe('true');
  expect(button().textContent).toBe('Cancel neutral picker');
  expect(state().status).toContain('Click a neutral area');

  await act(async () => { await pickLayer2NeutralAt(0.5, 0.5); });
  expect(host.sampleLinearPrint).toHaveBeenCalledWith('s1', 0.5, 0.5, 2);
  // [0.5, 0.6, 0.7] is the model's own hand check: temperature 93, tint 23.
  expect(adjustments().temperature).toBe(93);
  expect(adjustments().tint).toBe(23);
  expect(state().undo).toHaveLength(1);
  expect(state().tool).toBe('select');
  expect(state().status).toContain('temperature 93');
  expect(state().status).toContain('tint 23');
  // The note under the button outlives the status line (the next view render
  // clears that one), so a photographer can still read what was written.
  expect(div.querySelector('[data-testid=layer2-neutral-note]')?.textContent)
    .toContain('Picked neutral: temperature 93, tint 23');
  expect(button().getAttribute('aria-pressed')).toBe('false');
});

it('says when the sample needed clamping, and still writes the slider limits', async () => {
  host.sampleLinearPrint.mockImplementation(async () => sample([0.35, 0.4, 0.6]));
  await click();
  await act(async () => { await pickLayer2NeutralAt(0.25, 0.5); });
  expect(adjustments().temperature).toBe(100);
  expect(adjustments().tint).toBe(-88);
  expect(state().status).toContain('clamped');
  expect(div.querySelector('[data-testid=layer2-neutral-note]')?.textContent).toContain('±100');
  expect(state().tool).toBe('select');
});

it('refuses an impossible sample with a readable reason and writes nothing', async () => {
  host.sampleLinearPrint.mockImplementation(async () => sample([3, 0.5, 0.5]));
  await click();
  await act(async () => { await pickLayer2NeutralAt(0.5, 0.5); });
  expect(adjustments().temperature).toBe(0);
  expect(adjustments().tint).toBe(0);
  expect(state().undo).toHaveLength(0);
  expect(state().status).toContain('more saturated than temperature and tint');
  expect(div.querySelector('[data-testid=layer2-neutral-note]')?.textContent).toContain('more saturated');
  // The tool stays armed: the next click can pick a better spot.
  expect(state().tool).toBe('layer2-neutral');
});
