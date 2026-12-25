// RAW-02 flow evidence: desktop session paths against synthetic state only.
// This file never opens a real photograph, host or GPU.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  canSaveSidecar, decodeSidecar, encodeSidecar, hasUnsupportedProcessVersion,
  newSidecar, renderProcessVersion, sidecarProcessVersion,
} from '@shared/sidecar';
import { NEW_PHOTO_DEFAULTS, newPhotoSidecar } from '@shared/newPhotoDefaults';
import { StockCatalog } from '@shared/stocks';
import { newHole, newPair } from '@shared/pair';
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
  HostCallError: class extends Error {
    readonly code: string;
    readonly method: string;
    constructor(method: string, code: string, message: string) {
      super(message); this.code = code; this.method = method;
    }
  },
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

  it('rejects PV2 on a PV1-only host and unknown process version 99', () => {
    const pv1Only = { ...hello, process_versions: [1] } as HelloResult;
    session.sessionStore.setState({ hello: pv1Only, hostState: { phase: 'ready', hello: pv1Only }, sidecar: newSidecar() });
    expect(session.canChooseProcessVersion(state())).toBe(false);
    session.setProcessVersion(2);
    expect(state().sidecar.processVersion).toBeUndefined();

    const unknown = { ...newSidecar(), processVersion: 99 };
    session.sessionStore.setState({ hello, hostState: { phase: 'ready', hello }, sidecar: unknown });
    expect(hasUnsupportedProcessVersion(unknown, [1, 2])).toBe(true);
    expect(canSaveSidecar(unknown, [1, 2])).toBe(false);
    expect(session.canChooseProcessVersion(state())).toBe(false);
    session.setProcessVersion(1);
    expect(state().sidecar.processVersion).toBe(99);
    expect(() => renderProcessVersion(unknown, [1, 2])).toThrow(/Unsupported photograph process version/);
  });
});

describe('RAW-02 neutral picker request version and late response', () => {
  function wireHost(replyVersion: () => number | undefined) {
    const calls: { method: string; params: Record<string, unknown> }[] = [];
    const transport = {
      kind: 'tauri' as const,
      request: async (method: string, params: Record<string, unknown>) => {
        calls.push({ method, params });
        return method === 'render_source'
          ? { result: { image: { width: 1, height: 1, row_bytes: 4, format: 'rgba8', color_space: 'sRGB' },
            generation: params.generation, process_version: replyVersion() }, payload: new Uint8Array(4) }
          : { result: { temperature_k: 6000, tint: 0, process_version: replyVersion() }, payload: new Uint8Array() };
      },
      state: async () => ({ phase: 'ready' as const, hello: {} as HelloResult }),
      onState: () => () => {}, onEvent: () => () => {},
      restart: async () => {}, diagnostics: async () => ({}),
    };
    return { calls, transport };
  }

  it('sends explicit process_version on pick_neutral and render_source and rejects mismatched replies', async () => {
    const { Host } = await import('../../../../desktop/src/host/client');
    let replyVersion: number | undefined = 2;
    const { calls, transport } = wireHost(() => replyVersion);
    const host = new Host(transport);
    await host.pickNeutral('s1', 0.5, 0.5, 2, 'left');
    await host.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 7, process_version: 2 });
    expect(calls.find((call) => call.method === 'pick_neutral')?.params)
      .toMatchObject({ session: 's1', x: 0.5, y: 0.5, side: 'left', process_version: 2 });
    expect(calls.find((call) => call.method === 'render_source')?.params)
      .toMatchObject({ session: 's1', long_edge: 2560, generation: 7, process_version: 2 });
    replyVersion = 1;
    await expect(host.pickNeutral('s1', 0.5, 0.5, 2)).rejects.toThrow(/process version/i);
    await expect(host.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 8, process_version: 2 }))
      .rejects.toThrow(/process version/i);
  });

  it('rejects a missing process_version echo on multi-version hosts and allows a legacy PV1 host', async () => {
    const { Host } = await import('../../../../desktop/src/host/client');
    const make = (processVersions: number[]) => new Host({
      kind: 'tauri' as never,
      request: async (method: string, params: Record<string, unknown>) => {
        if (method === 'render_source') {
          return { result: { image: { width: 1, height: 1, row_bytes: 4, format: 'rgba8', color_space: 'sRGB' },
            generation: params.generation }, payload: new Uint8Array(4) };
        }
        return { result: { temperature_k: 6000, tint: 0 }, payload: new Uint8Array() };
      },
      state: async () => ({ phase: 'ready', hello: { ...hello, process_versions: processVersions } as HelloResult }),
      onState: () => () => {}, onEvent: () => () => {},
      restart: async () => {}, diagnostics: async () => ({}),
    });
    const multi = make([1, 2]);
    for (const version of [1, 2]) {
      await expect(multi.pickNeutral('s1', 0.5, 0.5, version)).rejects.toThrow(/process version/i);
      await expect(multi.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 1, process_version: version }))
        .rejects.toThrow(/process version/i);
    }
    const legacy = make([1]);
    expect(await legacy.pickNeutral('s1', 0.5, 0.5, 1)).toEqual({ temperature_k: 6000, tint: 0 });
    expect((await legacy.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 1, process_version: 1 })).width).toBe(1);
    await expect(legacy.renderSource('s1', { long_edge: 2560, display: 'srgb', generation: 1, process_version: 2 }))
      .rejects.toThrow(/process version/i);
  });

  it('ignores a late neutral response after a process-version switch and disarms the tool', async () => {
    let finish!: (value: { temperature_k: number; tint: number }) => void;
    fake.pick.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    session.startNeutralPick();
    expect(state().tool).toBe('neutral');
    const pending = session.pickNeutralAt(0.5, 0.5);
    await settle();
    expect(fake.pick).toHaveBeenCalledWith('s1', 0.5, 0.5, 1);
    session.setProcessVersion(2);
    expect(state().sidecar.processVersion).toBe(2);
    expect(state().tool).toBe('select');
    finish({ temperature_k: 7000, tint: 10 });
    await pending;
    expect(state().sidecar.decode).toEqual(newSidecar().decode);
  });

  it('drops a late neutral response after tool cancel or a photo switch and switch-back', async () => {
    let finish!: (value: { temperature_k: number; tint: number }) => void;
    fake.pick.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    session.startNeutralPick();
    const cancelled = session.pickNeutralAt(0.4, 0.4);
    await settle();
    session.setTool('select');
    finish({ temperature_k: 7000, tint: 10 });
    await cancelled;
    expect(state().sidecar.decode.whiteBalance).toBe('As Shot');

    const selection = state().selection, engineSession = state().engineSession;
    fake.pick.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    session.startNeutralPick();
    const switched = session.pickNeutralAt(0.5, 0.5);
    await settle();
    session.sessionStore.setState({ selection: '/owned/b.ARW', engineSession: 's2' });
    session.sessionStore.setState({ selection, engineSession });
    finish({ temperature_k: 7100, tint: 11 });
    await switched;
    expect(state().sidecar.decode.whiteBalance).toBe('As Shot');
  });

  it('keeps only the latest RAW neutral click on out-of-order double-clicks', async () => {
    let first!: (value: { temperature_k: number; tint: number }) => void;
    let second!: (value: { temperature_k: number; tint: number }) => void;
    fake.pick
      .mockImplementationOnce(() => new Promise((resolve) => { first = resolve; }))
      .mockImplementationOnce(() => new Promise((resolve) => { second = resolve; }));
    session.startNeutralPick();
    const p1 = session.pickNeutralAt(0.2, 0.2);
    const p2 = session.pickNeutralAt(0.8, 0.8);
    await settle();
    second({ temperature_k: 6200, tint: 5 });
    await p2;
    expect(state().sidecar.decode).toMatchObject({ whiteBalance: 'Custom', temperature: 6200, tint: 5 });
    first({ temperature_k: 8000, tint: 30 });
    await p1;
    expect(state().sidecar.decode).toMatchObject({ temperature: 6200, tint: 5 });
  });

  it('does not let a late first RAW click overwrite a failed second click', async () => {
    let late!: (value: { temperature_k: number; tint: number }) => void;
    fake.pick
      .mockImplementationOnce(() => new Promise((resolve) => { late = resolve; }))
      .mockRejectedValueOnce(new Error('The sample is clipped'));
    session.startNeutralPick();
    const stale = session.pickNeutralAt(0.3, 0.3);
    const failed = session.pickNeutralAt(0.7, 0.7);
    await settle();
    await failed;
    expect(state().tool).toBe('neutral');
    late({ temperature_k: 7600, tint: 20 });
    await stale;
    expect(state().sidecar.decode).toEqual(newSidecar().decode);
  });

  it('invalidates an in-flight RAW pick when the session or full-resolution redecode generation changes', async () => {
    let first!: (value: { temperature_k: number; tint: number }) => void;
    fake.pick.mockImplementationOnce(() => new Promise((resolve) => { first = resolve; }));
    session.startNeutralPick();
    const p1 = session.pickNeutralAt(0.5, 0.5);
    await settle();
    session.sessionStore.setState({ engineSession: 's2' });
    session.sessionStore.setState({ engineSession: 's1' });
    session.startNeutralPick();
    let second!: (value: { temperature_k: number; tint: number }) => void;
    fake.pick.mockImplementationOnce(() => new Promise((resolve) => { second = resolve; }));
    const p2 = session.pickNeutralAt(0.4, 0.4);
    await settle();
    session.sessionStore.setState({ redecoding: true });
    session.sessionStore.setState({ redecoding: false, nativeSize: { width: 7028, height: 4688 } });
    second({ temperature_k: 7400, tint: 15 });
    await p2;
    expect(state().sidecar.decode).toEqual(newSidecar().decode);
    first({ temperature_k: 6000, tint: 0 });
    await p1;
    expect(state().sidecar.decode).toEqual(newSidecar().decode);
  });

  it('a rejected out-of-bounds second RAW click still supersedes the in-flight first click', async () => {
    let first!: (value: { temperature_k: number; tint: number }) => void;
    fake.pick.mockImplementationOnce(() => new Promise((resolve) => { first = resolve; }));
    session.startNeutralPick();
    const p1 = session.pickNeutralAt(0.5, 0.5);
    await settle();
    await session.pickNeutralAt(1.5, 0.5);
    first({ temperature_k: 6700, tint: 9 });
    await p1;
    expect(state().sidecar.decode).toEqual(newSidecar().decode);
  });

  it('keeps an in-flight pick across unrelated updates without deep-serializing state', async () => {
    let finish!: (value: { temperature_k: number; tint: number }) => void;
    fake.pick.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    session.startNeutralPick();
    const pending = session.pickNeutralAt(0.5, 0.5);
    await settle();
    const stringify = vi.spyOn(JSON, 'stringify');
    try {
      session.sessionStore.setState({ status: 'unrelated' });
      expect(stringify).not.toHaveBeenCalled();
    } finally {
      stringify.mockRestore();
    }
    finish({ temperature_k: 6300, tint: 12 });
    await pending;
    expect(state().sidecar.decode).toMatchObject({ whiteBalance: 'Custom', temperature: 6300, tint: 12 });
  });
});

describe('RAW-02 original image cache across a process-version switch', () => {
  it('refreshes the decoded original with explicit process_version and isolates in-flight switches', async () => {
    await session.refreshOriginal();
    await settle();
    expect(fake.source).toHaveBeenCalledTimes(1);
    expect(fake.source).toHaveBeenLastCalledWith('s1', expect.objectContaining({ process_version: 1, generation: expect.any(Number) }));
    session.setProcessVersion(2);
    await settle();
    await session.refreshOriginal();
    await settle();
    expect(fake.source).toHaveBeenCalledTimes(2);
    expect(fake.source).toHaveBeenLastCalledWith('s1', expect.objectContaining({ process_version: 2 }));

    session.setProcessVersion(1);
    await settle();
    let finish!: (im: RgbaImage) => void;
    fake.source.mockImplementationOnce(() => new Promise<RgbaImage>((resolve) => { finish = resolve; }));
    const pending = session.refreshOriginal();
    await settle();
    expect(fake.source).toHaveBeenCalledTimes(3);
    expect(fake.source).toHaveBeenLastCalledWith('s1', expect.objectContaining({ process_version: 1 }));
    session.setProcessVersion(2);
    await settle();
    session.setProcessVersion(1);
    await settle();
    finish(image('stale'));
    await pending;
    await settle();
    expect(frames.frameImages.original?.colorSpace).not.toBe('stale');
    expect(fake.source.mock.calls.at(-1)?.[1]).toMatchObject({ process_version: 1 });
  });

  it('keys the original display cache entry by process version', async () => {
    const { cachedDisplayDescriptor } = await import('../../../../desktop/src/state/displayRecipe');
    const snapshot = {
      ...state(), selection: '/owned/a.ARW', view: { ...state().view, fit: true },
      sidecar: { ...newSidecar(), processVersion: 1 as const },
    };
    const pv1 = cachedDisplayDescriptor('original', snapshot);
    const pv2 = cachedDisplayDescriptor('original', { ...snapshot, sidecar: { ...snapshot.sidecar, processVersion: 2 as const } });
    expect(pv1).not.toBeNull();
    expect(pv2).not.toBeNull();
    expect((pv1!.configuration as { processVersion?: number }).processVersion).toBe(1);
    expect((pv2!.configuration as { processVersion?: number }).processVersion).toBe(2);
    expect(JSON.stringify(pv1)).not.toBe(JSON.stringify(pv2));
  });

  it('refreshes the visible original when undo/redo switches the process version', async () => {
    session.sessionStore.setState({
      sidecar: { ...newSidecar(), processVersion: 1 },
      undo: [], redo: [], view: { ...state().view, fit: true },
    });
    session.setProcessVersion(2);
    await settle();
    session.setOriginal(true);
    await settle();
    expect(frames.frameImages.original).not.toBeNull();
    const callsBeforeUndo = fake.source.mock.calls.length;
    const versionBeforeUndo = state().imageVersion;
    session.undo();
    await settle();
    expect(sidecarProcessVersion(state().sidecar)).toBe(1);
    expect(state().showingOriginal).toBe(true);
    expect(frames.frameImages.original).not.toBeNull();
    expect(fake.source.mock.calls.length).toBeGreaterThan(callsBeforeUndo);
    expect(state().imageVersion).toBeGreaterThan(versionBeforeUndo);
    const callsBeforeRedo = fake.source.mock.calls.length;
    session.redo();
    await settle();
    expect(sidecarProcessVersion(state().sidecar)).toBe(2);
    expect(frames.frameImages.original).not.toBeNull();
    expect(fake.source.mock.calls.length).toBeGreaterThan(callsBeforeRedo);
  });

  it('discards a decoded source started before a full-resolution redecode', async () => {
    let finish!: (im: RgbaImage) => void;
    fake.source.mockImplementationOnce(() => new Promise<RgbaImage>((resolve) => { finish = resolve; }));
    const pending = session.refreshOriginal();
    await settle();
    session.sessionStore.setState({ redecoding: true });
    session.sessionStore.setState({ redecoding: false, nativeSize: { width: 7028, height: 4688 } });
    finish(image('stale'));
    await pending;
    await settle();
    expect(frames.frameImages.original?.colorSpace).not.toBe('stale');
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

  it('binds the native creation token returned by sidecar_save and reuses it', async () => {
    const token = { key: '/owned/a.json', base: 'b'.repeat(64), reader: 1, instance: 'a'.repeat(32) };
    fake.save.mockResolvedValueOnce({ path: '/owned/a.json', token });
    session.setAdjustments((adjustments) => ({ ...adjustments, exposure: 0.5 }));
    expect(await session.flushSave()).toBe(true);
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(token);
    expect(fake.save.mock.calls.at(-1)?.[1]).not.toHaveProperty('_spkRevision');

    fake.save.mockResolvedValueOnce({ path: '/owned/a.json', token: null });
    session.setAdjustments((adjustments) => ({ ...adjustments, exposure: 0.75 }));
    expect(await session.flushSave()).toBe(true);
    expect(fake.save.mock.calls.at(-1)?.[1]).toMatchObject({ _spkRevision: token });
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(token);
  });

  it('keeps path-string sidecar_save results compatible with legacy callers', async () => {
    fake.save.mockResolvedValueOnce('/owned/a.json');
    session.setAdjustments((adjustments) => ({ ...adjustments, exposure: 0.5 }));
    expect(await session.flushSave()).toBe(true);
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toBeUndefined();
  });

  it('keeps the creation token through undo before first save, redo and continuous saves', async () => {
    const token = { key: '/owned/a.json', base: 'c'.repeat(64), reader: 1, instance: 'a'.repeat(32) };
    fake.save.mockResolvedValueOnce({ path: '/owned/a.json', token });
    session.beginGesture();
    session.setAdjustments((adjustments) => ({ ...adjustments, exposure: 0.5 }));
    expect(state().undo.length).toBeGreaterThan(0);
    expect(await session.flushSave()).toBe(true);
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(token);

    session.undo();
    expect(state().sidecar.adjustments.exposure).toBe(0);
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(token);
    fake.save.mockResolvedValueOnce({ path: '/owned/a.json', token: null });
    expect(await session.flushSave()).toBe(true);
    expect(fake.save.mock.calls.at(-1)?.[1]).toMatchObject({ _spkRevision: token });

    session.redo();
    expect(state().sidecar.adjustments.exposure).toBe(0.5);
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(token);
    fake.save.mockResolvedValueOnce({ path: '/owned/a.json', token: null });
    expect(await session.flushSave()).toBe(true);
    expect(fake.save.mock.calls.at(-1)?.[1]).toMatchObject({ _spkRevision: token });

    session.setAdjustments((adjustments) => ({ ...adjustments, exposure: 0.75 }));
    fake.save.mockResolvedValueOnce({ path: '/owned/a.json', token: null });
    expect(await session.flushSave()).toBe(true);
    expect(fake.save.mock.calls.at(-1)?.[1]).toMatchObject({ _spkRevision: token });
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(token);
  });

  it('attaches a minted token to an undo frame restored while the first save is in flight', async () => {
    const token = { key: '/owned/a.json', base: 'd'.repeat(64), reader: 1, instance: 'a'.repeat(32) };
    let resolveFirst!: (value: unknown) => void;
    fake.save.mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }));
    session.beginGesture();
    session.setAdjustments((adjustments) => ({ ...adjustments, exposure: 0.5 }));
    const saving = session.flushSave();
    await settle();
    expect(fake.save).toHaveBeenCalledTimes(1);
    session.undo();
    expect(state().sidecar.adjustments.exposure).toBe(0);
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toBeUndefined();
    fake.save.mockResolvedValueOnce({ path: '/owned/a.json', token: null });
    resolveFirst({ path: '/owned/a.json', token });
    expect(await saving).toBe(true);
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(token);
    expect(fake.save).toHaveBeenCalledTimes(2);
    expect(fake.save.mock.calls[1]?.[1]).toMatchObject({ _spkRevision: token });
  });

  it('keeps pair sidecar and hole tokens through first save, undo/redo and repeated writes', async () => {
    const pairToken = { key: '/owned/pair.json', base: 'e'.repeat(64), reader: 1, instance: 'f'.repeat(32) };
    const holeToken = { key: '/owned/a.json', base: '1'.repeat(64), reader: 2, instance: 'f'.repeat(32) };
    fake.save.mockImplementation(async (path: string, sidecar: Record<string, unknown>) => {
      if (path === '/owned/a.ARW') return { path: '/owned/a.json', token: sidecar._spkRevision ? null : holeToken };
      if (path === '/owned/pair.spektrapair') return { path: '/owned/pair.json', token: sidecar._spkRevision ? null : pairToken };
      return { path: '/owned/a.json', token: null };
    });
    const pair = { ...newPair('/owned'), left: newHole('/owned/a.ARW') };
    session.sessionStore.setState({
      selection: '/owned/pair.spektrapair', picked: ['/owned/pair.spektrapair'],
      sidecar: newSidecar(), pair, pairLayer: 'film', pairInfo: null, undo: [], redo: [],
    });
    session.undoBoundary();
    session.setDecode((decode) => ({ ...decode, tint: decode.tint + 5 }));
    expect(await session.flushSave()).toBe(true);
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(pairToken);
    expect(fake.save.mock.calls.some(([path, document]) => path === '/owned/a.ARW'
      && (document as Record<string, unknown>)._spkRevision === undefined)).toBe(true);
    expect(fake.pairSave).toHaveBeenCalledTimes(1);

    session.undoBoundary();
    session.setDecode((decode) => ({ ...decode, tint: decode.tint + 5 }));
    expect(await session.flushSave()).toBe(true);
    expect(fake.save.mock.calls.some(([path, document]) => path === '/owned/a.ARW'
      && (document as Record<string, unknown>)._spkRevision === holeToken)).toBe(true);
    expect(fake.save.mock.calls.at(-1)?.[1]).toMatchObject({ _spkRevision: pairToken });
    expect(fake.pairSave.mock.calls.length).toBeGreaterThanOrEqual(2);

    session.undo();
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(pairToken);
    expect(await session.flushSave()).toBe(true);
    expect(fake.save.mock.calls.at(-1)?.[1]).toMatchObject({ _spkRevision: pairToken });
    session.redo();
    expect((state().sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(pairToken);
    expect(await session.flushSave()).toBe(true);
    expect(fake.save.mock.calls.at(-1)?.[1]).toMatchObject({ _spkRevision: pairToken });
  });

  it('does not let an in-flight save pollute a switched or reopened document or pair', async () => {
    const { createSidecarPersistence, sidecarContent } = await import('../../../../desktop/src/state/sidecarPersistence');
    const tokenA = { key: '/owned/a.json', base: '2'.repeat(64), reader: 1, instance: '3'.repeat(32) };
    const tokenB = { key: '/owned/b.json', base: '4'.repeat(64), reader: 2, instance: '3'.repeat(32) };
    const tokenA2 = { key: '/owned/a.json', base: '5'.repeat(64), reader: 3, instance: '3'.repeat(32) };
    const makePersistence = (initial: Record<string, unknown>) => {
      const state = {
        hello, savedGeometry: {}, lastSavedAt: null, savingEdits: false, externalEditConflict: false,
        status: '', lastError: null, ...initial,
      };
      const persistence = createSidecarPersistence({
        get: () => state as never,
        set: (patch) => { Object.assign(state, patch); },
        canSave: () => true,
        pendingPairDecodes: new Map(),
        writePairDecode: async () => {},
        noteError: vi.fn(),
      });
      return { state, persistence };
    };

    let resolveSwitch!: (value: unknown) => void;
    fake.save.mockImplementationOnce(() => new Promise((resolve) => { resolveSwitch = resolve; }));
    fake.pairSave.mockClear();
    const first = makePersistence({ selection: '/owned/a.ARW', sidecar: newSidecar(), pair: newPair('/owned') });
    first.persistence.scheduleSave();
    const savingSwitch = first.persistence.flushSave();
    await Promise.resolve();
    await Promise.resolve();
    expect(fake.save).toHaveBeenCalledTimes(1);
    const rawB = { ...encodeSidecar(newSidecar()), _spkRevision: tokenB };
    first.persistence.adoptSavedSelection('/owned/b.ARW', rawB, null);
    Object.assign(first.state, { selection: '/owned/b.ARW', sidecar: decodeSidecar(rawB), pair: null, savedGeometry: {} });
    resolveSwitch({ path: '/owned/a.json', token: tokenA });
    expect(await savingSwitch).toBe(true);
    expect((first.state.sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(tokenB);
    expect(first.persistence.documentContent('/owned/a.ARW')).toBeNull();
    expect(first.persistence.documentContent('/owned/b.ARW')).not.toBeNull();
    expect(first.persistence.pairContent('/owned/a.ARW')).toBeNull();
    expect(first.state.savedGeometry).toEqual({});
    expect(fake.pairSave).not.toHaveBeenCalled();

    fake.save.mockReset();
    fake.pairSave.mockClear();
    let resolveReopen!: (value: unknown) => void;
    fake.save.mockImplementationOnce(() => new Promise((resolve) => { resolveReopen = resolve; }));
    const second = makePersistence({ selection: '/owned/a.ARW', sidecar: newSidecar(), pair: newPair('/owned') });
    second.persistence.scheduleSave();
    const savingReopen = second.persistence.flushSave();
    await Promise.resolve();
    await Promise.resolve();
    expect(fake.save).toHaveBeenCalledTimes(1);
    const rawA2 = { ...encodeSidecar(newSidecar()), _spkRevision: tokenA2 };
    const pairDocA2 = '{"reopened":true}';
    second.persistence.adoptSavedSelection('/owned/a.ARW', rawA2, pairDocA2);
    Object.assign(second.state, { sidecar: decodeSidecar(rawA2), pair: { ...newPair('/owned'), spacingMM: 2 }, savedGeometry: {} });
    resolveReopen({ path: '/owned/a.json', token: tokenA });
    expect(await savingReopen).toBe(true);
    expect((second.state.sidecar.raw as Record<string, unknown>)._spkRevision).toEqual(tokenA2);
    expect(second.persistence.documentContent('/owned/a.ARW')).toBe(sidecarContent(rawA2));
    expect(second.persistence.pairContent('/owned/a.ARW')).toBe(pairDocA2);
    expect(second.state.savedGeometry).toEqual({});
    expect(fake.pairSave).not.toHaveBeenCalled();
  });
});
