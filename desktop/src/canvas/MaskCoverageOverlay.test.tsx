// @vitest-environment jsdom
//
// The O overlay is a plain `mask_preview` round trip: the layer's mask fields go
// to the host, the returned coverage becomes a canvas. These tests pin the
// request the host receives — including for a print-side dodge/burn layer, which
// has no grade fields of its own — and that a hidden layer never asks at all.

import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ADJUSTMENTS_DEFAULT } from '@shared/adjustments';
import { GEOMETRY_DEFAULT } from '@shared/geometry';
import { createDodgeBurnLayer, createLocalAdjustment, type LocalAdjustment } from '@shared/localAdjust';
import { ALL_FEATURES } from '@shared/params';
import { newSidecar } from '@shared/sidecar';
vi.mock('../host/client', () => ({ HostCallError: class extends Error {}, host: () => ({}) }));
vi.mock('../platform', () => ({
  platform: () => ({ log: vi.fn(), sidecarSave: async () => '' }),
  baseName: (p: string) => p,
  dirName: (p: string) => p,
}));
import { setLanguage } from '../i18n';
import { installHostPort, type HostPort, type MaskPreviewOptions, type MaskPreviewReply } from '../ports/host';
import type { HelloResult } from '@shared/protocol';
import { sessionStore } from '../state/session';
import { LinearSubjectNotice, type LinearSubjectDisplay } from './SubjectNotice';
import { MaskCoverageOverlay } from './MaskCoverageOverlay';

let root: Root;
let div: HTMLDivElement;
const preview = vi.fn(async (_session: string, _options: MaskPreviewOptions): Promise<MaskPreviewReply> => ({ pixels: new Uint8Array(4) }));
const putImageData = vi.fn();

const hello: HelloResult = {
  protocol: 1,
  host_version: 'test',
  build_info: 'test',
  backend: { api: 'vulkan', device_name: 'test' },
  capabilities: null,
  resources_dir: '',
  methods: ['mask_preview'],
  process_versions: [1, 2],
};

function installHost() {
  installHostPort({
    maskPreview: (session: string, options: MaskPreviewOptions) => preview(session, options),
  } as unknown as HostPort);
}

const render = async (layer: LocalAdjustment | ReturnType<typeof createDodgeBurnLayer>) =>
  act(async () => root.render(
    <MaskCoverageOverlay session="session-1" layer={layer} frameWidth={200} frameHeight={100}
      left={0} top={0} width={400} height={200} />,
  ));

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('React', React);
  setLanguage('english');
  preview.mockClear();
  putImageData.mockClear();
  const ctx = {
    createImageData: (width: number, height: number) => ({ data: new Uint8ClampedArray(width * height * 4) }),
    putImageData,
  } as unknown as CanvasRenderingContext2D;
  Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', {
    configurable: true,
    value: vi.fn(() => ctx),
  });
  installHost();
  sessionStore.setState({
    sidecar: { ...newSidecar(), processVersion: 2 },
    hello,
    gate: ALL_FEATURES,
    maskOverlayMode: 'red',
    pair: null,
    selection: '/photos/frame.arw',
  });
  div = document.createElement('div');
  document.body.append(div);
  root = createRoot(div);
});

afterEach(async () => {
  await act(async () => root.unmount());
  div.remove();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it.each([
  ['colour', false, 'colour-based mask'],
  ['ellipse', false, 'centred ellipse'],
  ['ai', true, 'CPU generated'],
] as const)('discloses %s and clears stale hints on the next response', async (source, cpu, message) => {
  preview.mockResolvedValueOnce({ pixels: new Uint8Array(4), subjectOutcome: {
    source, cache: 'none', inferred: cpu, model: 'isnet', provider: cpu ? 'CPU' : null,
    requested_ep: 'auto', requested_device: 0, device: null, cpu_fallback: cpu,
    reason: cpu ? 'provider_unavailable' : 'model_missing',
  } });
  await render(createLocalAdjustment('subject'));
  await act(async () => { vi.advanceTimersByTime(100); });
  expect(div.textContent).toContain(message);
  await render(createLocalAdjustment('radial'));
  await act(async () => { vi.advanceTimersByTime(100); });
  expect(div.querySelector('[data-testid=subject-outcome]')).toBeNull();
});

it('requests coverage for a local mask and draws it', async () => {
  const layer: LocalAdjustment = { ...createLocalAdjustment('radial'), id: 'local-1', cx: 0.4, cy: 0.6, radius: 0.2, feather: 0.3 };
  await render(layer);
  await act(async () => { vi.advanceTimersByTime(100); });

  expect(preview).toHaveBeenCalledTimes(1);
  const [session, options] = preview.mock.calls[0]!;
  expect(session).toBe('session-1');
  // Coverage is requested at a 1024 px long edge, whatever the on-screen size.
  expect(options.width).toBe(1024);
  expect(options.height).toBe(512);
  expect(options.process_version).toBe(2);
  expect(options.layer).toMatchObject({ kind: 'radial', cx: 0.4, cy: 0.6, radius: 0.2, feather: 0.3, invert: false });
  // The frame's own geometry travels with the request, not the canvas's.
  expect(options.geometry).toEqual(GEOMETRY_DEFAULT);
  expect(options.source_geometry).toEqual(GEOMETRY_DEFAULT);
  const canvas = div.querySelector('[data-testid=mask-coverage]') as HTMLCanvasElement;
  expect(canvas).not.toBeNull();
  expect(putImageData).toHaveBeenCalledTimes(1);
  expect(canvas.style.visibility).toBe('visible');
});

it('requests coverage for a print-side dodge/burn layer with the same shape fields', async () => {
  // A dodge/burn layer has no exposure/contrast/… of its own; `mask_preview`
  // reads shape and `enabled` only, so the shape must arrive unchanged.
  const layer = { ...createDodgeBurnLayer('linear'), id: 'dodge-1', x0: 0.1, y0: 0.2, x1: 0.8, y1: 0.9, feather: 0.25, invert: true };
  await render(layer);
  await act(async () => { vi.advanceTimersByTime(100); });

  expect(preview).toHaveBeenCalledTimes(1);
  const [, options] = preview.mock.calls[0]!;
  expect(options.layer).toMatchObject({
    kind: 'linear', x0: 0.1, y0: 0.2, x1: 0.8, y1: 0.9, feather: 0.25, invert: true,
  });
  // Optional on a print-side layer, and the host wants a boolean.
  expect(typeof options.layer.invert).toBe('boolean');
});

it('draws nothing and asks nothing for a hidden layer', async () => {
  const layer = { ...createDodgeBurnLayer('radial'), id: 'dodge-2', ev: 2, enabled: false };
  await render(layer);
  await act(async () => { vi.advanceTimersByTime(500); });

  expect(preview).not.toHaveBeenCalled();
  const canvas = div.querySelector('[data-testid=mask-coverage]') as HTMLCanvasElement;
  expect(canvas.style.visibility).toBe('hidden');
});

it('matches the coverage buffer to the preview size', async () => {
  // The request is capped at 1024 px on the long edge, so a 4000 px print never
  // allocates a 4000 px coverage buffer.
  const layer = { ...createDodgeBurnLayer('radial'), id: 'dodge-3' };
  preview.mockResolvedValueOnce({ pixels: new Uint8Array(1024 * 512) });
  await act(async () => root.render(
    <MaskCoverageOverlay session="session-1" layer={layer} frameWidth={4000} frameHeight={2000}
      left={0} top={0} width={800} height={400} />,
  ));
  await act(async () => { vi.advanceTimersByTime(100); });
  const [, options] = preview.mock.calls[0]!;
  expect(options).toMatchObject({ width: 1024, height: 512 });
  expect(ADJUSTMENTS_DEFAULT.dodgeBurn).toEqual([]);
});

it('shows the drawn linear pass fallback, prioritizes heuristics and clears on ordinary draws', async () => {
  const ref = React.createRef<LinearSubjectDisplay>();
  const cpu = {
    source: 'ai', cache: 'none', inferred: true, model: 'isnet', provider: 'CPU',
    requested_ep: 'auto', requested_device: 0, device: null, cpu_fallback: true, reason: 'provider_unavailable',
  } as const;
  const local = { ...cpu, source: 'ellipse', reason: 'degenerate_mask' } as const;
  await act(async () => root.render(<LinearSubjectNotice ref={ref} hidden={false} />));
  expect(div.textContent).toBe('');
  await act(async () => ref.current!.show(cpu, local));
  expect(div.textContent).toContain('centred ellipse');
  await act(async () => ref.current!.show(cpu));
  expect(div.textContent).toContain('CPU generated');
  await act(async () => ref.current!.show());
  expect(div.textContent).toBe('');
});
