// @vitest-environment jsdom
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import type { HelloResult } from '@shared/protocol';
import type { RetouchOp } from '@shared/retouch';
import { newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';

const hostFake = vi.hoisted(() => ({
  open: vi.fn(),
  openPair: vi.fn(),
  close: vi.fn(),
  cancel: vi.fn(),
  renderView: vi.fn(),
  renderProof: vi.fn(),
  retouchSync: vi.fn(),
  setProfileRoots: vi.fn(),
  probe: vi.fn(),
  transport: { request: vi.fn() },
}));

const packFake = vi.hoisted(() => ({ profileRoots: vi.fn() }));

vi.mock('../ports/host', () => ({ hostPort: () => hostFake }));
vi.mock('../ports/packs', () => ({ packPort: () => packFake }));
vi.mock('../image/colorSpace', () => ({ paintOutput: vi.fn() }));

import { FilmTrials } from './FilmTrials';
import { sessionStore } from '../state/session';

const catalog = new StockCatalog([
  { id: 'kodak_portra_400', name: 'Kodak Portra 400', stage: 'filming', type: 'negative', use: 'still', hasPreviewLUT: true },
  { id: 'kodak_gold_200', name: 'Kodak Gold 200', stage: 'filming', type: 'negative', use: 'still', hasPreviewLUT: true },
  { id: 'kodak_portra_endura', name: 'Kodak Portra Endura', stage: 'printing', type: 'paper', use: 'still', hasPreviewLUT: true },
]);

const retouchOp: RetouchOp = {
  id: 'retouch-trial-1',
  enabled: true,
  mode: 'fast',
  feather: 0.2,
  protectSubject: false,
  seed: 7,
  strokes: [{ radius: 0.04, points: [[0.3, 0.3], [0.35, 0.35]] }],
};

let root: Root;
let container: HTMLDivElement;

describe('FilmTrials', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);

    packFake.profileRoots.mockResolvedValue([]);
    hostFake.open.mockResolvedValue({ session: 'trial-session-1', width: 800, height: 600 });
    hostFake.close.mockResolvedValue(undefined);
    hostFake.cancel.mockResolvedValue(false);
    hostFake.retouchSync.mockResolvedValue({ applied_count: 1, cache_hits: 0, elapsed_ms: 2 });
    hostFake.setProfileRoots.mockResolvedValue(undefined);
    hostFake.renderView.mockResolvedValue({
      width: 4,
      height: 4,
      data: new Uint8Array(64),
      format: 'rgba8',
      colorSpace: 'sRGB',
      tier: 'live',
      reprinted: false,
      ms: 2,
    });
    const sc = structuredClone(newSidecar());
    sc.params.filmStock = 'kodak_portra_400';
    sc.params.printStock = 'kodak_portra_endura';
    sc.retouch = [retouchOp];
    const hello = {
      protocol: 1,
      host_version: '3.5.0',
      build_info: 'test',
      backend: { api: 'mock', device_name: 'Mock GPU' },
      capabilities: null,
      resources_dir: '',
      methods: ['render_view', 'render_proof', 'retouch_sync'],
      frame_options: [],
    } as HelloResult;
    sessionStore.setState({
      selection: 'D:/photos/portrait.ARW',
      engineSession: 'editor-1',
      batchExporting: false,
      developing: false,
      redecoding: false,
      hello,
      hostState: { phase: 'ready', hello },
      gate: structuredClone(ALL_FEATURES),
      nativeSize: { width: 4000, height: 3000 },
      metadata: {},
      pair: null,
      pairInfo: null,
      displaySpace: 'srgb',
      catalog,
      sidecar: sc,
    });
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
  });

  it('syncs retouch ops onto the trial session before the fast renderView path and does not re-sync redundantly across stocks', async () => {
    const order: string[] = [];
    hostFake.retouchSync.mockImplementation(async () => {
      order.push('retouchSync');
      return { applied_count: 1, cache_hits: 0, elapsed_ms: 2 };
    });
    hostFake.renderView.mockImplementation(async () => {
      order.push('renderView');
      return {
        width: 4,
        height: 4,
        data: new Uint8Array(64),
        format: 'rgba8',
        colorSpace: 'sRGB',
        tier: 'live',
        reprinted: false,
        ms: 2,
      };
    });

    await act(async () => {
      root.render(<FilmTrials />);
    });
    const trigger = container.querySelector('[data-testid="film-trials-trigger"]') as HTMLButtonElement;
    expect(trigger).not.toBeNull();

    await act(async () => {
      trigger.click();
    });

    await vi.waitFor(() => {
      expect(hostFake.renderView).toHaveBeenCalledTimes(2);
    });

    expect(hostFake.retouchSync).toHaveBeenCalledTimes(1);
    expect(hostFake.retouchSync).toHaveBeenCalledWith(
      'trial-session-1',
      expect.arrayContaining([expect.objectContaining({ id: 'retouch-trial-1' })]),
      expect.any(String),
    );
    expect(order[0]).toBe('retouchSync');
    expect(order.slice(1)).toEqual(['renderView', 'renderView']);
  });
});
