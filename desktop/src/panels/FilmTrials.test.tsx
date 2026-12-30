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
vi.mock('../ports/exportHost', () => ({ exportHostPort: () => hostFake }));
vi.mock('../ports/packs', () => ({ packPort: () => packFake }));
vi.mock('../image/colorSpace', () => ({ paintOutput: vi.fn(() => true) }));

import { FilmTrials } from './FilmTrials';
import { clearPreparedSession } from '../export/recipePrep';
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

const trialButton = (name: string) =>
  document.querySelector<HTMLButtonElement>('[data-testid="film-trials-' + name + '"]')!;
async function replaceHost() {
  const hello = { ...sessionStore.getState().hello! };
  await act(async () => sessionStore.setState({ hello, hostState: { phase: 'ready', hello } }));
}

function usePrintPack(proof = false) {
  const { sidecar, hello: original } = sessionStore.getState();
  const hello = { ...original!, methods: proof ? ['render_proof'] : original!.methods };
  sessionStore.setState({ sidecar: { ...sidecar, packs: { print: { id: 'test-paper', version: '1' } } },
    hello, hostState: { phase: 'ready', hello } });
  packFake.profileRoots.mockResolvedValue(['paper-root']);
}

describe('FilmTrials', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    clearPreparedSession(hostFake, 'trial-session-1');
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

  it('sends per-frame roots and reinstalls brush strokes on a new host with the same session id', async () => {
    usePrintPack();
    await act(async () => root.render(<FilmTrials />));
    await act(async () => trialButton('trigger').click());
    expect(hostFake.retouchSync).toHaveBeenCalledOnce();
    expect(hostFake.setProfileRoots).not.toHaveBeenCalled();
    expect(hostFake.renderView.mock.calls[0]![2].profile_roots).toEqual(['paper-root']);
    await replaceHost();
    await act(async () => trialButton('cancel').click());
    expect(hostFake.close).not.toHaveBeenCalled();
    hostFake.renderView.mockClear();
    hostFake.retouchSync.mockClear();
    packFake.profileRoots.mockResolvedValue(['new-root']);
    await act(async () => trialButton('trigger').click());
    expect(hostFake.renderView).toHaveBeenCalled();
    expect(hostFake.retouchSync).toHaveBeenCalledOnce();
    expect(hostFake.setProfileRoots).not.toHaveBeenCalled();
    expect(hostFake.renderView.mock.calls[0]![2].profile_roots).toEqual(['new-root']);
    expect(hostFake.retouchSync.mock.invocationCallOrder[0]).toBeLessThan(hostFake.renderView.mock.invocationCallOrder[0]!);
  });

  it('isolates a late retouch acknowledgment from the next host with the same handle', async () => {
    let done!: () => void;
    hostFake.retouchSync.mockImplementationOnce(() => new Promise<void>(resolve => { done = resolve; }));
    await act(async () => root.render(<FilmTrials />));
    await act(async () => trialButton('trigger').click());
    expect(hostFake.retouchSync).toHaveBeenCalledOnce();
    await replaceHost();
    await act(async () => trialButton('cancel').click());
    await act(async () => done());
    expect(hostFake.renderView).not.toHaveBeenCalled();
    expect(hostFake.close).not.toHaveBeenCalled();
    await act(async () => trialButton('trigger').click());
    expect(hostFake.retouchSync).toHaveBeenCalledTimes(2);
    expect(hostFake.renderView).toHaveBeenCalledTimes(2);
  });

  it.each(['live', 'proof', 'closed'])('drops old %s requests after losing ownership during preparation', async path => {
    usePrintPack(path === 'proof');
    let resume!: () => void;
    const pending = new Promise<void>(resolve => { resume = resolve; });
    packFake.profileRoots.mockReturnValueOnce(pending.then(() => ['paper-root']));
    await act(async () => root.render(<FilmTrials />));
    await act(async () => trialButton('trigger').click());
    expect(packFake.profileRoots).toHaveBeenCalledOnce();
    if (path === 'closed') await act(async () => trialButton('cancel').click());
    else await replaceHost();
    await act(async () => resume());
    expect(hostFake.setProfileRoots).not.toHaveBeenCalled();
    expect(hostFake.retouchSync).not.toHaveBeenCalled();
    expect(hostFake.renderView).not.toHaveBeenCalled();
    expect(hostFake.renderProof).not.toHaveBeenCalled();
    if (path === 'closed') {
      expect(hostFake.close).toHaveBeenCalledExactlyOnceWith('trial-session-1');
    } else {
      expect(hostFake.cancel).not.toHaveBeenCalled();
      expect(hostFake.close).not.toHaveBeenCalled();
      expect(trialButton('apply').disabled).toBe(true);
    }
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
    expect(hostFake.renderView.mock.calls.map(([, , opts]) => opts.profile_roots)).toEqual([[], []]);
  });
});
