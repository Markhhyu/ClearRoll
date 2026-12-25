// RAW-02 flow evidence: desktop session paths against synthetic state only.
// This file never opens a real photograph, host or GPU.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { decodeSidecar, encodeSidecar, newSidecar, sidecarProcessVersion } from '@shared/sidecar';
import { NEW_PHOTO_DEFAULTS, newPhotoSidecar } from '@shared/newPhotoDefaults';
import { StockCatalog } from '@shared/stocks';
import { newPair } from '@shared/pair';
import type { HelloResult } from '@shared/protocol';
import type { RgbaImage } from '../../../../desktop/src/host/client';
import type * as SessionModule from '../../../../desktop/src/state/session';
import type * as FramesModule from '../../../../desktop/src/state/frames';
import stockData from '../../../../assets/FilmStocks/StockCatalog.json';

const fake = vi.hoisted(() => ({
  source: vi.fn(), pick: vi.fn(), redecode: vi.fn(), renderView: vi.fn(), render: vi.fn(),
  open: vi.fn(), openPair: vi.fn(), close: vi.fn(), setParams: vi.fn(), thumbnail: vi.fn(),
  load: vi.fn(), save: vi.fn(), confirm: vi.fn(), message: vi.fn(), log: vi.fn(),
  profileRoots: vi.fn(), pairLoad: vi.fn(), pairSave: vi.fn(), pairCreate: vi.fn(),
  listImages: vi.fn(), expandPaths: vi.fn(),
}));

vi.mock('../../../../desktop/src/ports/host', () => ({
  HostCallError: class extends Error {},
  hostPort: () => ({
    renderSource: fake.source, pickNeutral: fake.pick, redecode: fake.redecode,
    renderView: fake.renderView, render: fake.render, open: fake.open, openPair: fake.openPair,
    close: fake.close, setParams: fake.setParams, thumbnail: fake.thumbnail,
    setProfileRoots: async () => {}, state: async () => ({ phase: 'ready', hello: { process_versions: [1, 2] } }),
    onState: () => () => {},
  }),
}));
vi.mock('../../../../desktop/src/ports/packs', () => ({
  packPort: () => ({ profileRoots: fake.profileRoots, list: async () => ({ packs: [] }) }),
}));
vi.mock('../../../../desktop/src/platform', () => ({
  platform: () => ({
    log: fake.log, sidecarLoad: fake.load, sidecarSave: fake.save, setTitle: async () => {},
    confirm: fake.confirm, message: fake.message, listImages: fake.listImages, expandPaths: fake.expandPaths,
    pairLoad: fake.pairLoad, pairSave: fake.pairSave, pairCreate: fake.pairCreate,
    storeRead: async () => null, storeWrite: async () => {}, pathExists: async () => false,
    ensureDir: async () => {}, onOpenPaths: () => {}, onDrop: () => {}, takeLaunchPaths: async () => [],
  }),
  baseName: (p: string) => p.split(/[\\/]/).pop() ?? p,
  dirName: (p: string) => p.replace(/[\\/][^\\/]*$/, ''),
}));

let session: typeof SessionModule;
let frames: typeof FramesModule;
const state = () => session.sessionStore.getState();
const hello = {
  methods: ['render_view', 'render_source', 'pick_neutral', 'redecode'],
  process_versions: [1, 2],
} as HelloResult;
const image = (colorSpace = 'sRGB'): RgbaImage => ({
  width: 6, height: 4, data: new Uint8Array(96), colorSpace, format: 'rgba8',
});
const settle = () => vi.advanceTimersByTimeAsync(1);

beforeEach(async () => {
  vi.useFakeTimers();
  vi.resetModules();
  vi.clearAllMocks();
  fake.source.mockImplementation(async (_sid: string, opts: { display?: string }) =>
    image(opts.display === 'display-p3' ? 'Display P3' : 'sRGB'));
  fake.pick.mockResolvedValue({ temperature_k: 6300, tint: 12 });
  fake.redecode.mockResolvedValue({ width: 6, height: 4 });
  fake.renderView.mockImplementation(async (_sid: string, tier: string) =>
    ({ ...image(), tier, reprinted: true, ms: 1 }));
  fake.render.mockImplementation(async (_sid: string, tier: string) =>
    ({ ...image(), tier, reprinted: true, ms: 1 }));
  fake.open.mockResolvedValue({ session: 's2', width: 6, height: 4, kind: 'raw', metadata: {} });
  fake.close.mockResolvedValue(undefined);
  fake.setParams.mockResolvedValue({});
  fake.thumbnail.mockRejectedValue(new Error('No fixture thumbnail'));
  fake.load.mockResolvedValue(null);
  fake.save.mockResolvedValue('/owned/a.json');
  fake.confirm.mockResolvedValue(false);
  fake.message.mockResolvedValue(undefined);
  fake.profileRoots.mockResolvedValue([]);
  fake.listImages.mockResolvedValue([]);
  fake.expandPaths.mockResolvedValue([]);
  fake.pairLoad.mockResolvedValue(null);
  fake.pairSave.mockResolvedValue('/owned/pair.json');
  fake.pairCreate.mockResolvedValue({ path: '/owned/pair.spektrapair', name: 'pair.spektrapair', size: 1, mtime_ms: 1 });
  session = await import('../../../../desktop/src/state/session');
  frames = await import('../../../../desktop/src/state/frames');
  session.sessionStore.setState({
    selection: '/owned/a.ARW', picked: ['/owned/a.ARW'], engineSession: 's1',
    hello, hostState: { phase: 'ready', hello }, frameKind: 'raw',
    nativeSize: { width: 6000, height: 4000 }, sidecar: newSidecar(),
  });
});
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers(); });

describe('RAW-02 PV2 new photo and version boundaries', () => {
  it('keeps the PV1 new-photo default while explicit PV2 saves, undoes and reopens', async () => {
    const catalog = new StockCatalog(stockData.stocks);
    const fresh = newPhotoSidecar(catalog, NEW_PHOTO_DEFAULTS);
    expect(sidecarProcessVersion(fresh)).toBe(1);
    expect('processVersion' in fresh).toBe(false);
    session.sessionStore.setState({
      catalog, sidecar: fresh, selection: '/owned/new.ARW', picked: ['/owned/new.ARW'],
      engineSession: 's1', frameKind: 'raw', nativeSize: { width: 6000, height: 4000 }, undo: [], redo: [],
    });
    expect(session.canChooseProcessVersion(state())).toBe(true);
    session.setProcessVersion(2);
    expect(state().sidecar.processVersion).toBe(2);
    await session.flushSave();
    const saved = decodeSidecar(fake.save.mock.calls.at(-1)?.[1]);
    expect(saved.processVersion).toBe(2);
    await settle();
    expect(fake.renderView).toHaveBeenCalledWith('s1', expect.anything(), expect.objectContaining({ process_version: 2 }));
    session.undo();
    expect(state().sidecar.processVersion).toBeUndefined();
    session.redo();
    expect(state().sidecar.processVersion).toBe(2);
    await session.flushSave();

    fake.load.mockResolvedValue(encodeSidecar(saved));
    session.sessionStore.setState({ selection: null, engineSession: null, sidecar: fresh, undo: [], redo: [] });
    await session.select('/owned/new.ARW');
    await settle();
    expect(fake.open).toHaveBeenLastCalledWith('/owned/new.ARW', expect.anything(), expect.anything(), 2);
    expect(state().sidecar.processVersion).toBe(2);
    expect(state().undo).toHaveLength(0);
  });

  it('keeps Digital Intermediate and half-frame pairs on PV1', () => {
    const di = { ...newSidecar(), params: { ...newSidecar().params, digitalIntermediate: true } };
    session.sessionStore.setState({ sidecar: di });
    expect(session.canChooseProcessVersion(state())).toBe(false);
    session.setProcessVersion(2);
    expect(state().sidecar.processVersion).toBeUndefined();
    expect(state().undo).toHaveLength(0);

    session.sessionStore.setState({ sidecar: newSidecar(), pair: newPair('/owned'), pairInfo: null });
    expect(session.canChooseProcessVersion(state())).toBe(false);
    session.setProcessVersion(2);
    expect(state().sidecar.processVersion).toBeUndefined();
    expect(state().undo).toHaveLength(0);
  });
});

describe('RAW-02 neutral picker request version and late response', () => {
  async function latePickAcrossSwitch() {
    let finish!: (value: { temperature_k: number; tint: number }) => void;
    fake.pick.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    session.startNeutralPick();
    expect(state().tool).toBe('neutral');
    const pending = session.pickNeutralAt(0.5, 0.5);
    await settle();
    expect(fake.pick).toHaveBeenCalledWith('s1', 0.5, 0.5);
    session.setProcessVersion(2);
    expect(state().sidecar.processVersion).toBe(2);
    finish({ temperature_k: 7000, tint: 10 });
    await pending;
    return state();
  }

  it('reproduces a late PV1 neutral response landing on a PV2 photo', async () => {
    const s = await latePickAcrossSwitch();
    expect(s.sidecar.decode).toMatchObject({ whiteBalance: 'Custom', temperature: 7000, tint: 10 });
  });

  it.fails('ignores a late neutral pick response after a process-version switch', async () => {
    const s = await latePickAcrossSwitch();
    expect(s.sidecar.decode.whiteBalance).toBe('As Shot');
  });

  it('reproduces pick_neutral and render_source requests without a process version', async () => {
    const { Host } = await import('../../../../desktop/src/host/client');
    const calls: { method: string; params: Record<string, unknown> }[] = [];
    const transport = {
      kind: 'tauri' as const,
      request: async (method: string, params: Record<string, unknown>) => {
        calls.push({ method, params });
        return method === 'render_source'
          ? { result: { image: { width: 1, height: 1, row_bytes: 4, format: 'rgba8', color_space: 'sRGB' }, generation: 1 }, payload: new Uint8Array(4) }
          : { result: { temperature_k: 6000, tint: 0 }, payload: new Uint8Array() };
      },
      state: async () => ({ phase: 'ready' as const, hello: {} as HelloResult }),
      onState: () => () => {}, onEvent: () => () => {},
      restart: async () => {}, diagnostics: async () => ({}),
    };
    const host = new Host(transport);
    await host.pickNeutral('s1', 0.5, 0.5);
    await host.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 1 });
    expect(calls.find((call) => call.method === 'pick_neutral')?.params).not.toHaveProperty('process_version');
    expect(calls.find((call) => call.method === 'render_source')?.params).not.toHaveProperty('process_version');
  });
});

describe('RAW-02 original image cache across a process-version switch', () => {
  it('reproduces the original refresh being reused after switching PV1 to PV2', async () => {
    await session.refreshOriginal();
    await settle();
    expect(fake.source).toHaveBeenCalledTimes(1);
    session.setProcessVersion(2);
    await settle();
    await session.refreshOriginal();
    await settle();
    expect(fake.source).toHaveBeenCalledTimes(1);
  });

  it.fails('refreshes the decoded original after a process-version switch', async () => {
    await session.refreshOriginal();
    await settle();
    session.setProcessVersion(2);
    await settle();
    await session.refreshOriginal();
    await settle();
    expect(fake.source).toHaveBeenCalledTimes(2);
  });

  it.fails('keys the original display cache entry by process version', async () => {
    const { cachedDisplayDescriptor } = await import('../../../../desktop/src/state/displayRecipe');
    const snapshot = {
      ...state(), selection: '/owned/a.ARW', view: { ...state().view, fit: true },
      sidecar: { ...newSidecar(), processVersion: 1 as const },
    };
    const pv1 = cachedDisplayDescriptor('original', snapshot);
    const pv2 = cachedDisplayDescriptor('original', { ...snapshot, sidecar: { ...snapshot.sidecar, processVersion: 2 as const } });
    expect(pv1).not.toBeNull();
    expect(JSON.stringify(pv1)).not.toBe(JSON.stringify(pv2));
  });
});

describe('RAW-02 save revision token and conflict recovery', () => {
  it('preserves the native reader token through sidecar edit and encode', () => {
    const token = { key: '/owned/a.json', base: 'a'.repeat(64), reader: 7 };
    const raw = { ...encodeSidecar(newSidecar()), _spkRevision: token };
    const decoded = decodeSidecar(raw);
    expect(decoded.raw._spkRevision).toEqual(token);
    decoded.adjustments = { ...decoded.adjustments, exposure: 0.75 };
    expect(encodeSidecar(decoded)._spkRevision).toEqual(token);
  });

  it('keeps unsaved edits on EXTERNAL_EDIT_CONFLICT and stops autosave until reload', async () => {
    session.setAdjustments((adjustments) => ({ ...adjustments, exposure: 0.75 }));
    fake.save.mockRejectedValueOnce(new Error('EXTERNAL_EDIT_CONFLICT: changed outside'));
    expect(await session.flushSave()).toBe(false);
    expect(state().externalEditConflict).toBe(true);
    expect(state().sidecar.adjustments.exposure).toBe(0.75);
    expect(fake.save).toHaveBeenCalledTimes(1);
    expect(await session.flushSave()).toBe(false);
    expect(fake.save).toHaveBeenCalledTimes(1);
    await session.select('/owned/b.ARW');
    expect(state().selection).toBe('/owned/a.ARW');
    await session.reloadExternalEdits();
    expect(state().sidecar.adjustments.exposure).toBe(0.75);
    fake.confirm.mockResolvedValueOnce(true);
    await session.reloadExternalEdits();
    await settle();
    expect(state().externalEditConflict).toBe(false);
    expect(state().sidecar.adjustments.exposure).toBe(0);
  });
});
