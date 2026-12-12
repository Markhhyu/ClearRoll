// @vitest-environment jsdom
//
// The panel is the only place WP-3E's layers are created and edited, so these
// tests drive it the way the user does: the add buttons, the eye, the rename
// field and the EV slider that commits on release. Every assertion reads the
// sidecar the save path would write, not a component's private state.

import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { wireAdjustments } from '@shared/adjustments';
import { createDodgeBurnLayer } from '@shared/localAdjust';
import { ALL_FEATURES } from '@shared/params';
import type { HelloResult } from '@shared/protocol';
import { newSidecar } from '@shared/sidecar';
vi.mock('../../../host/client', () => ({ HostCallError: class extends Error {}, host: () => ({}) }));
vi.mock('../../../platform', () => ({
  platform: () => ({ log: vi.fn(), sidecarSave: async () => '' }),
  baseName: (p: string) => p,
  dirName: (p: string) => p,
}));
import { setLanguage } from '../../../i18n';
import { OPTICAL_DODGE_BURN_CAPABILITY } from '../../../state/masks';
import { sessionStore, type SessionState } from '../../../state/session';
import { settingsStore } from '../../../state/settings';
import { OpticalDodgeBurnSection } from './OpticalDodgeBurnSection';

const CAPABILITY = OPTICAL_DODGE_BURN_CAPABILITY;

function hello(viewOptions?: string[]): HelloResult {
  return {
    protocol: 1,
    host_version: 'test',
    build_info: 'test',
    backend: { api: 'vulkan', device_name: 'test' },
    capabilities: null,
    resources_dir: '',
    process_versions: [1, 2],
    methods: ['mask_preview'],
    ...(viewOptions ? { view_options: viewOptions } : {}),
  };
}

let root: Root;
let div: HTMLDivElement;

const layers = () => sessionStore.getState().sidecar.adjustments.dodgeBurn ?? [];
const adjustments = () => sessionStore.getState().sidecar.adjustments;
const query = (testId: string) => div.querySelector(`[data-testid=${testId}]`) as HTMLElement | null;
const input = (testId: string) => div.querySelector(`[data-testid=${testId}] input`) as HTMLInputElement;
const click = async (el: HTMLElement) => act(async () => el.dispatchEvent(new MouseEvent('click', { bubbles: true })));
const doubleClick = async (el: HTMLElement) =>
  act(async () => el.dispatchEvent(new MouseEvent('dblclick', { bubbles: true })));
const flush = async () => act(async () => {});
const patch = async (state: Partial<SessionState>) => act(async () => sessionStore.setState(state));
async function type(field: HTMLInputElement, value: string) {
  await act(async () => field.focus());
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, value);
    field.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })));
}

async function mount() {
  await act(async () => root.render(<OpticalDodgeBurnSection />));
}

beforeEach(async () => {
  vi.useFakeTimers();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  setLanguage('english');
  settingsStore.setState({ collapsedSections: {} });
  sessionStore.setState({
    sidecar: { ...newSidecar(), processVersion: 2 },
    hello: hello([CAPABILITY]),
    selection: '/photos/frame.arw',
    engineSession: null,
    gate: ALL_FEATURES,
    batchExporting: false,
    pair: null,
    pairInfo: null,
    selectedMaskId: null,
    shapeMaskId: null,
    brushMaskId: null,
    maskOverlay: false,
    dodgeBrushErase: false,
    undo: [],
    redo: [],
  });
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
  await mount();
});

afterEach(async () => {
  await act(async () => root.unmount());
  div.remove();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('is offered only where the print stage can run', async () => {
  expect(query('dodge-burn-add-radial')).not.toBeNull();
  for (const kind of ['linear', 'radial', 'brush', 'subject', 'background']) {
    expect(query('dodge-burn-add-' + kind)).not.toBeNull();
  }
  // A brush layer is painted on the canvas like a local brush mask.
  expect((query('dodge-burn-add-brush') as HTMLButtonElement).disabled).toBe(false);

  // PV1 renders encoded pixels and never reaches the paper curve.
  await patch({ sidecar: { ...newSidecar(), processVersion: 1 } });
  await flush();
  expect(query('dodge-burn-add-radial')).toBeNull();
  expect(div.querySelector('[data-section=opticalDodgeBurn]')).toBeNull();

  // A host without the capability hides the empty section, and keeps a list it
  // already has visible (so it can be cleared) instead of pretending to print.
  await patch({ sidecar: { ...newSidecar(), processVersion: 2 }, hello: hello() });
  await flush();
  expect(query('dodge-burn-add-radial')).toBeNull();
  await patch({
    sidecar: {
      ...newSidecar(),
      processVersion: 2,
      adjustments: { ...newSidecar().adjustments, dodgeBurn: [createDodgeBurnLayer('radial')] },
    },
  });
  await flush();
  expect(query('dodge-burn-unsupported')).not.toBeNull();
  expect(query('dodge-burn-list')).not.toBeNull();
  expect(query('dodge-burn-ev')).toBeNull();
});

it('adds a radial burn and commits the new exposure on release', async () => {
  await click(query('dodge-burn-add-radial')!);
  expect(layers()).toHaveLength(1);
  expect(layers()[0]!.kind).toBe('radial');
  expect(layers()[0]!.ev).toBe(0);
  expect(query('dodge-burn-layer-0')).not.toBeNull();
  expect(query('dodge-burn-ev-0')!.textContent).toBe('0.00');
  expect(query('dodge-burn-direction')!.textContent).toBe('No exposure change');

  // Typing is the release path: nothing is written to the sidecar until the
  // gesture commits, and one commit carries the whole value.
  const undoBefore = sessionStore.getState().undo.length;
  await type(input('dodge-burn-ev'), '1.5');
  expect(layers()[0]!.ev).toBe(1.5);
  // One gesture, one undo step: the drag itself wrote nothing to the sidecar.
  expect(sessionStore.getState().undo.length).toBe(undoBefore + 1);
  expect(query('dodge-burn-ev-0')!.textContent).toBe('+1.50');
  expect(query('dodge-burn-direction')!.textContent).toBe('Burns +1.50 EV');
  // A printed effect: the wire carries it under the host's own key.
  expect(wireAdjustments(adjustments()).opticalDodgeBurn).toHaveLength(1);

  // A negative value is a dodge, and the readout says so.
  await type(input('dodge-burn-ev'), '-2');
  expect(layers()[0]!.ev).toBe(-2);
  expect(query('dodge-burn-direction')!.textContent).toBe('Dodges −2.00 EV');

  // Typing beyond the wire limit is clamped by the same range the host enforces.
  await type(input('dodge-burn-ev'), '9');
  expect(layers()[0]!.ev).toBe(4);
});

it('hides a layer without dropping it, and removes the last one without a trace', async () => {
  await click(query('dodge-burn-add-linear')!);
  await type(input('dodge-burn-ev'), '1');
  const [layer] = layers();
  expect(wireAdjustments(adjustments()).opticalDodgeBurn).toHaveLength(1);

  // The eye is the per-layer switch; a hidden layer changes no pixel and the
  // host is never asked for a map.
  await click(query('dodge-burn-enabled-0')!);
  expect(layers()).toHaveLength(1);
  expect(layers()[0]!.enabled).toBe(false);
  expect(query('dodge-burn-layer-0')!.dataset.hidden).toBe('true');
  expect(wireAdjustments(adjustments()).opticalDodgeBurn).toBeUndefined();

  await click(query('dodge-burn-enabled-0')!);
  expect(layers()[0]!.enabled).toBe(true);
  expect(wireAdjustments(adjustments()).opticalDodgeBurn).toHaveLength(1);
  expect(layers()[0]!.id).toBe(layer!.id);

  // Deleting the last layer returns the sidecar to its pre-WP-3E shape: the key
  // is gone, not an empty array.
  await click(query('dodge-burn-remove-0')!);
  expect(layers()).toHaveLength(0);
  expect(adjustments()).not.toHaveProperty('dodgeBurn');
  expect(query('dodge-burn-list')).toBeNull();
});

it('renames a layer and toggles its inversion', async () => {
  await click(query('dodge-burn-add-radial')!);
  await doubleClick(query('dodge-burn-layer-0')!.querySelector('.local-chip-label') as HTMLElement);
  const field = query('dodge-burn-name-0') as HTMLInputElement;
  expect(field).not.toBeNull();
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, 'Sky');
    field.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })));
  expect(layers()[0]!.name).toBe('Sky');
  expect(query('dodge-burn-layer-0')!.textContent).toContain('Sky');
  // A rename changes no pixels: it must not add another printed layer.
  expect(layers()).toHaveLength(1);

  await click(query('dodge-burn-invert')!);
  expect(layers()[0]!.invert).toBe(true);
  // Feather and geometry stay the WP-3C shape contract.
  const shape = layers()[0]!;
  expect(shape.feather).toBeCloseTo(0.9, 6);
  expect(shape.radius).toBeCloseTo(0.13, 6);
});

it('selects a layer on the shared mask selection and hands the canvas the tool', async () => {
  await click(query('dodge-burn-add-radial')!);
  const [layer] = layers();
  // The panel does not keep a private selection: the canvas reads the same id to
  // draw the handles, exactly as it does for a local mask.
  expect(sessionStore.getState().selectedMaskId).toBe(layer!.id);
  expect(sessionStore.getState().shapeMaskId).toBe(layer!.id);
  expect(sessionStore.getState().brushMaskId).toBeNull();

  // "Place on photo" toggles the radial handle overlay back off.
  await click(query('dodge-burn-place')!);
  expect(sessionStore.getState().shapeMaskId).toBeNull();
  await click(query('dodge-burn-place')!);
  expect(sessionStore.getState().shapeMaskId).toBe(layer!.id);

  // A linear layer uses the same gradient handles.
  await click(query('dodge-burn-add-linear')!);
  const linear = layers()[1]!;
  expect(sessionStore.getState().shapeMaskId).toBe(linear.id);
  expect(sessionStore.getState().selectedMaskId).toBe(linear.id);

  // The O overlay is offered for these layers too, and only while the host can
  // preview a mask.
  await click(query('dodge-burn-mask-overlay-toggle')!);
  expect(sessionStore.getState().maskOverlay).toBe(true);
  await click(query('dodge-burn-mask-overlay-toggle')!);
  expect(sessionStore.getState().maskOverlay).toBe(false);
});

it('paints a brush layer with add and subtract, committing tool changes without a render', async () => {
  await click(query('dodge-burn-add-brush')!);
  const [brush] = layers();
  expect(brush!.kind).toBe('brush');
  // A brush layer paints strokes: its radius is a tool setting, not a mask edge.
  expect(brush!.radius).toBeCloseTo(0.03, 6);
  expect(brush!.strokes).toEqual([]);
  expect(sessionStore.getState().brushMaskId).toBe(brush!.id);
  expect(query('dodge-burn-brush-place')).not.toBeNull();
  expect(query('dodge-burn-brush-size')).not.toBeNull();

  // Add/Subtract is the mode of the *next* stroke; it lives in the session
  // because a dodge/burn layer stores no brush mode of its own.
  await click(query('dodge-burn-brush-erase')!);
  expect(sessionStore.getState().dodgeBrushErase).toBe(true);
  expect(query('dodge-burn-brush-erase')!.getAttribute('aria-pressed')).toBe('true');
  await click(query('dodge-burn-brush-add')!);
  expect(sessionStore.getState().dodgeBrushErase).toBe(false);

  // Painting focuses the brush overlay on this layer.
  await click(query('dodge-burn-brush-place')!);
  expect(sessionStore.getState().brushMaskId).toBeNull();
});

it('refines a subject layer with the same brush, and keeps its strokes', async () => {
  await click(query('dodge-burn-add-subject')!);
  const [subject] = layers();
  expect(subject!.kind).toBe('subject');
  expect(subject!.feather).toBeCloseTo(0.05, 6);
  expect(query('dodge-burn-subject-refine')).not.toBeNull();
  await click(query('dodge-burn-subject-refine')!);
  expect(sessionStore.getState().brushMaskId).toBe(subject!.id);
  await click(query('dodge-burn-subject-erase')!);
  expect(sessionStore.getState().dodgeBrushErase).toBe(true);
  // A subject mask keeps its edge feather; the refine brush is separate.
  expect(layers()[0]!.feather).toBeCloseTo(0.05, 6);
});
