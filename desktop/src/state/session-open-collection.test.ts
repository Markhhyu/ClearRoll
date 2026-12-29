// Returning from the Library to the already-open photograph preserves the
// active engine session unless the on-disk sidecar changed underneath it.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { HelloResult, HostState } from '@shared/protocol';
import type * as StocksModule from '@shared/stocks';
import type * as SessionModule from './session';
import { StockCatalog } from '@shared/stocks';
import { addImportedFiles, emptyCatalog, FILTERS_DEFAULT } from '@shared/catalog';
import type { FileEntry } from '../platform';

const fake = vi.hoisted(() => ({
  loadCatalog: vi.fn(),
  state: vi.fn(),
  read: vi.fn(),
  snapshot: vi.fn(),
  checkAccess: vi.fn(),
  diskSidecars: new Map<string, unknown>(),
  open: vi.fn(async () => ({ session: 's1', width: 6, height: 4, kind: 'raw', metadata: { orientation: 1 } })),
  close: vi.fn(async () => {}),
}));

vi.mock('@shared/stocks', async (original) => ({ ...(await original<typeof StocksModule>()), loadCatalog: fake.loadCatalog }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: fake.checkAccess }));
vi.mock('../app/liveImages', () => ({ source: vi.fn(), sheet: () => ({}) }));
vi.mock('../app/libraryActions', () => ({
  notifyLibraryOpened: vi.fn(async () => {}),
  notifyLibraryRecipeSaved: vi.fn(async () => {}),
  closeLibraryView: vi.fn(),
  registerLibraryActions: vi.fn(),
}));
vi.mock('../ports/host', () => ({
  HostCallError: class extends Error {},
  hostPort: () => ({
    open: fake.open,
    close: fake.close,
    setParams: async () => ({}),
    render: async () => ({ width: 6, height: 4, data: new Uint8Array(96), colorSpace: 'sRGB', tier: 'preview', reprinted: false, ms: 1 }),
    thumbnail: async () => { throw new Error('No fixture thumbnail'); },
    onState: () => {},
    state: fake.state,
  }),
}));
vi.mock('../platform', () => ({
  platform: () => ({
    log: () => {},
    sidecarLoad: fake.read,
    sidecarSnapshot: fake.snapshot.getMockImplementation() ? fake.snapshot : undefined,
    sidecarSave: async (path: string, doc: unknown) => {
      fake.diskSidecars.set(path, doc);
      return path;
    },
    pairLoad: async () => null,
    listImages: async () => [],
    expandPaths: async () => [],
    setTitle: async () => {},
    pathExists: async () => true,
    onOpenPaths: () => {},
    onDrop: () => {},
    takeLaunchPaths: async () => [],
  }),
  baseName: (p: string) => p.split(/[\\/]/).pop() ?? p,
  dirName: (p: string) => p.replace(/[\\/][^\\/]*$/, ''),
}));

const catalog = new StockCatalog([
  { id: 'kodak_portra_400', name: 'Portra 400', stage: 'filming', use: 'still', type: 'negative', hasPreviewLUT: false },
  { id: 'cinestill_800t', name: 'CineStill 800T', stage: 'filming', use: 'still', type: 'negative', hasPreviewLUT: false },
]);
const ready = { phase: 'ready', hello: {} as HelloResult } as const satisfies HostState;
const makeEntries = (names: string[]): FileEntry[] =>
  names.map((n, i) => ({ path: `/photos/roll/${n}.ARW`, name: `${n}.ARW`, size: i + 1, mtime_ms: 0 }));

let session: typeof SessionModule;

beforeEach(async () => {
  vi.useFakeTimers();
  vi.spyOn(performance, 'now').mockReturnValue(10_000);
  vi.clearAllMocks();
  vi.resetModules();
  vi.stubGlobal('window', { addEventListener: vi.fn() });
  fake.state.mockResolvedValue(ready);
  fake.loadCatalog.mockResolvedValue(catalog);
  fake.diskSidecars.clear();
  fake.snapshot.mockReset();
  fake.checkAccess.mockReset().mockResolvedValue(undefined);
  fake.read.mockImplementation(async (path: string) => fake.diskSidecars.get(path) ?? null);
  let seq = 0;
  fake.open.mockImplementation(async () => ({
    session: `s${++seq}`,
    width: 6,
    height: 4,
    kind: 'raw',
    metadata: { orientation: 1 },
  }));
  session = await import('./session');
  session.sessionStore.setState({ catalog, hostState: ready });
});

afterEach(() => {
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('openCollection session preservation', () => {
  it('keeps new-photo defaults and refreshes an empty edit when only the source changed', async () => {
    const entries = makeEntries(['a']);
    const path = entries[0]!.path;
    let stamp = 'original';
    fake.snapshot.mockImplementation(async (_path, intent) => ({
      raw: null, token: intent === 'preview' ? { stamp } : { stamp, key: path, base: 'missing' },
    }));
    const reopen = () => session.openCollection('/photos/roll', entries, path);
    await session.focusForReview('/photos/roll', entries, path, () => {});
    const original = session.sessionStore.getState().sidecar;
    expect(original.params.filmStock).toBe('kodak_portra_400');
    expect(original.raw._spkRevision).toEqual({ stamp, key: path, base: 'missing' });
    await reopen();
    expect(fake.open).toHaveBeenCalledTimes(1);
    expect(fake.snapshot.mock.calls).toEqual([[path, 'edit'], [path, 'preview']]);
    stamp = 'replacement';
    await reopen();
    expect(fake.open).toHaveBeenCalledTimes(2);
    expect(fake.diskSidecars.size).toBe(0);
    session.setAdjustments(old => ({ ...old, exposure: 0.25 }));
    await session.flushSave();
    expect(fake.diskSidecars.get(path)).toMatchObject({
      _spkRevision: { stamp: 'replacement' }, adjustments: { exposure: 0.25 },
    });
  });

  it('refuses a native first edit without a usable receipt', async () => {
    fake.snapshot.mockResolvedValue({ raw: null, token: null });
    await session.openCollection('/photos/roll', makeEntries(['a']), '/photos/roll/a.ARW');
    expect(fake.open).not.toHaveBeenCalled();
    expect(fake.diskSidecars.size).toBe(0);
  });

  it('only compares the active photo on repeated review and refuses to adopt a replacement', async () => {
    const entries = makeEntries(['a']);
    const path = entries[0]!.path;
    const focus = () => session.focusForReview('/photos/roll', entries, path, () => {});
    let stamp = 'seen';
    fake.snapshot.mockImplementation(async (_path, intent) => ({
      raw: null, token: intent === 'preview' ? { stamp } : { stamp, key: path, base: 'missing' },
    }));
    await focus();
    const opened = session.sessionStore.getState().sidecar;
    await focus();
    stamp = 'other';
    await expect(focus()).rejects.toThrow('Photo changed');
    expect(fake.snapshot.mock.calls).toEqual([[path, 'edit'], [path, 'preview'], [path, 'preview']]);
    expect(fake.open).toHaveBeenCalledTimes(1);
    expect(session.sessionStore.getState().sidecar).toBe(opened);
    expect(fake.diskSidecars.size).toBe(0);
  });

  it('keeps the focused photo’s open error visible in a multi-photo collection', async () => {
    fake.open.mockRejectedValueOnce(new Error('Unreadable RAW'));
    await session.openCollection('/photos/roll', makeEntries(['a', 'b']), '/photos/roll/b.ARW');
    expect(session.sessionStore.getState().status).toContain('Unreadable RAW');
  });

  it('preserves engineSession and updates picked when re-entering the same collection focused on the active photo', async () => {
    const entries = makeEntries(['a', 'b']);
    await session.openCollection('/photos/roll', entries, '/photos/roll/a.ARW', ['/photos/roll/a.ARW']);
    expect(fake.open).toHaveBeenCalledTimes(1);
    expect(fake.close).not.toHaveBeenCalled();
    expect(session.sessionStore.getState().engineSession).toBe('s1');

    await session.openCollection('/photos/roll', entries, '/photos/roll/a.ARW', ['/photos/roll/a.ARW', '/photos/roll/b.ARW']);
    expect(fake.open).toHaveBeenCalledTimes(1);
    expect(fake.close).not.toHaveBeenCalled();
    expect(session.sessionStore.getState().engineSession).toBe('s1');
    expect(session.sessionStore.getState().picked).toEqual(['/photos/roll/a.ARW', '/photos/roll/b.ARW']);
  });

  it('preserves engineSession when the collection grows while staying focused on the active photo', async () => {
    const initial = makeEntries(['a']);
    await session.openCollection('/photos/roll', initial, '/photos/roll/a.ARW', ['/photos/roll/a.ARW']);
    expect(fake.open).toHaveBeenCalledTimes(1);

    const expanded = makeEntries(['a', 'b', 'c']);
    const status = session.sessionStore.getState().status;
    await session.openCollection('/photos/roll', expanded, '/photos/roll/a.ARW', ['/photos/roll/a.ARW', '/photos/roll/c.ARW']);
    expect(session.sessionStore.getState().status).toBe(status);
    expect(fake.open).toHaveBeenCalledTimes(1);
    expect(fake.close).not.toHaveBeenCalled();
    expect(session.sessionStore.getState().engineSession).toBe('s1');
    expect(session.sessionStore.getState().frames.map((f) => f.path)).toEqual(expanded.map((e) => e.path));
    expect(session.sessionStore.getState().picked).toEqual(['/photos/roll/a.ARW', '/photos/roll/c.ARW']);
  });

  it('reloads when the on-disk sidecar changed underneath the active photograph', async () => {
    const entries = makeEntries(['a', 'b']);
    await session.openCollection('/photos/roll', entries, '/photos/roll/a.ARW', ['/photos/roll/a.ARW']);
    expect(fake.open).toHaveBeenCalledTimes(1);
    await session.flushSave();

    fake.diskSidecars.set('/photos/roll/a.ARW', { version: 1, params: { filmStock: 'cinestill_800t' } });
    await session.openCollection('/photos/roll', entries, '/photos/roll/a.ARW', ['/photos/roll/a.ARW']);
    expect(fake.close).toHaveBeenCalledTimes(1);
    expect(fake.open).toHaveBeenCalledTimes(2);
    expect(session.sessionStore.getState().engineSession).toBe('s2');
    expect(session.sessionStore.getState().sidecar.params.filmStock).toBe('cinestill_800t');
  });
});

describe('live review and editor ownership', () => {
  const folder = '/photos/roll';
  const entries = makeEntries(['a', 'b']);
  const a = entries[0]!.path, b = entries[1]!.path;
  const state = () => session.sessionStore.getState();
  const edit = (exposure: number) => session.setAdjustments(old => ({ ...old, exposure }));
  async function setup() {
    const { libraryStore } = await import('./library');
    const { desktopAction } = await import('../app/desktopControl');
    const data = addImportedFiles(emptyCatalog(), folder, entries, 1000).catalog;
    libraryStore.setState({ ready: true, open: true, catalog: data, persistedCatalog: data,
      selection: [], filters: { ...FILTERS_DEFAULT }, busy: null, error: null });
    return { library: libraryStore.getState, liveState: () => desktopAction('live_state', {}, 'test'),
      focus: (target: string) => desktopAction('live_focus', { view: 'edit', target }, 'test') };
  }

  async function gradeRequest(undo: boolean) {
    const { focus } = await setup();
    const { desktopAction } = await import('../app/desktopControl');
    fake.snapshot.mockImplementation(async () => ({ raw: fake.diskSidecars.get(a) ?? null, token: { stamp: 'same' } }));
    await focus(a);
    vi.spyOn(session, 'previewLiveGrade').mockResolvedValue({
      width: 6, height: 4, data: new Uint8Array(96).fill(128), format: 'rgba8',
      colorSpace: 'sRGB', tier: 'preview', reprinted: false, ms: 1,
    });
    const { token } = await desktopAction('live_grade', { exposure: 35 }, 'test') as { token: string };
    const apply = () => desktopAction('live_apply', { token }, 'test');
    if (!undo) return apply;
    const { undoToken } = await apply() as { undoToken: string };
    expect(state().sidecar.adjustments.exposure).toBe(0.35);
    return () => desktopAction('live_undo', { token: undoToken }, 'test');
  }

  it.each(['apply', 'undo'])('rejects grade %s if access changes during the photo read', async action => {
    const run = await gradeRequest(action === 'undo');
    const before = state();
    const disk = fake.diskSidecars.get(a);
    fake.snapshot.mockImplementationOnce(async () => {
      fake.checkAccess.mockRejectedValue(new Error('Agent access changed'));
      return { raw: disk ?? null, token: before.sidecar.raw._spkRevision };
    });
    await expect(run()).rejects.toThrow('Agent access changed');
    expect(fake.checkAccess).toHaveBeenLastCalledWith('desktop_check_access', { access: 'test' });
    expect(state().sidecar).toBe(before.sidecar);
    expect(state().undo).toBe(before.undo);
    expect(session.hasPendingEdits()).toBe(false);
    await vi.advanceTimersByTimeAsync(600);
    expect(fake.diskSidecars.get(a)).toBe(disk);
  });

  it.each(['apply', 'undo'])('keeps manual edits made during the last grade %s access check', async action => {
    const run = await gradeRequest(action === 'undo');
    const disk = fake.diskSidecars.get(a);
    fake.checkAccess.mockResolvedValueOnce(undefined).mockImplementationOnce(async () => edit(0.6));
    await expect(run()).rejects.toThrow(/changed/i);
    expect(state().sidecar.adjustments.exposure).toBe(0.6);
    expect(session.hasPendingEdits()).toBe(true);
    expect(fake.diskSidecars.get(a)).toBe(disk);
    await vi.advanceTimersByTimeAsync(600);
    expect(fake.diskSidecars.get(a)).toMatchObject({ adjustments: { exposure: 0.6 } });
  });

  it('refuses live focus before flushing a queued adjustment and leaves its original timer alone', async () => {
    const { liveState, focus, library } = await setup();
    await session.openCollection(folder, entries, a);
    await session.flushSave();
    const before = fake.diskSidecars.get(a);
    edit(0.75);
    const draft = state().sidecar;
    await expect(focus(b)).rejects.toThrow(/edit/i);
    expect(await liveState()).toMatchObject({ pendingEdits: true, saving: false });
    expect(state().selection).toBe(a);
    expect(state().sidecar).toBe(draft);
    expect(library().open).toBe(true);
    expect(fake.diskSidecars.get(a)).toBe(before);
    await vi.advanceTimersByTimeAsync(501);
    expect(fake.diskSidecars.get(a)).toMatchObject({ adjustments: { exposure: 0.75 } });
    expect(await liveState()).toMatchObject({ pendingEdits: false });
  });

  it('reviews two new photos without autosaving open-time defaults, then saves a real edit', async () => {
    const { focus, library } = await setup();
    await focus(a);
    await vi.advanceTimersByTimeAsync(600);
    await focus(b);
    await vi.advanceTimersByTimeAsync(600);
    expect(state().selection).toBe(b);
    expect(library().open).toBe(false);
    expect(fake.diskSidecars.size).toBe(0);
    edit(0.5);
    await session.select(a);
    expect(fake.diskSidecars.get(b)).toMatchObject({ adjustments: { exposure: 0.5 } });
  });

  it('refuses to reuse a stale editor after an identical rewrite of the focused photo', async () => {
    const { focus } = await setup();
    const doc = { version: 1, params: { filmStock: 'cinestill_800t' } };
    fake.diskSidecars.set(a, { ...doc, _spkRevision: { stamp: 'first' } });
    await focus(a);
    await focus(a);
    expect(fake.open).toHaveBeenCalledTimes(1);
    const latest = { ...doc, _spkRevision: { stamp: 'second' } };
    fake.diskSidecars.set(a, latest);
    await expect(focus(a)).rejects.toThrow(/changed/i);
    await vi.advanceTimersByTimeAsync(600);
    expect(fake.diskSidecars.get(a)).toBe(latest);
  });

  it('does not recreate a removed document when reloading after a portrait undo', async () => {
    const { focus } = await setup();
    fake.diskSidecars.set(a, { version: 1 });
    await focus(a);
    fake.diskSidecars.delete(a);
    await session.select(a, { externalReload: true });
    await vi.advanceTimersByTimeAsync(600);
    expect(fake.diskSidecars.has(a)).toBe(false);
    edit(0.35);
    await vi.advanceTimersByTimeAsync(600);
    expect(fake.diskSidecars.get(a)).toMatchObject({ adjustments: { exposure: 0.35 } });
  });

  it('keeps the old editor when a new adjustment arrives during the target read', async () => {
    const { focus } = await setup();
    await session.openCollection(folder, entries, a);
    await session.flushSave();
    const before = fake.diskSidecars.get(a);
    let finish!: () => void;
    const reading = new Promise<null>(resolve => { finish = () => resolve(null); });
    fake.read.mockImplementation((path: string) => path === b ? reading : Promise.resolve(before));
    const pending = focus(b);
    await vi.advanceTimersByTimeAsync(1);
    expect(fake.read).toHaveBeenCalledWith(b);
    edit(0.6);
    finish();
    await expect(pending).rejects.toThrow();
    expect(state().selection).toBe(a);
    expect(state().sidecar.adjustments.exposure).toBe(0.6);
    expect(fake.diskSidecars.get(a)).toBe(before);
    expect(fake.close).not.toHaveBeenCalled();
  });

  it('does not discard a new edit queued by completion of the last save before handoff', async () => {
    await session.openCollection(folder, entries, a);
    await session.flushSave();
    fake.read.mockImplementationOnce(async () => { edit(0.2); return null; });
    const unsubscribe = session.sessionStore.subscribe((now, prev) => {
      if (prev.savingEdits && !now.savingEdits) edit(0.8);
    });
    try { await session.select(b); } finally { unsubscribe(); }
    expect(state().selection).toBe(a);
    expect(state().sidecar.adjustments.exposure).toBe(0.8);
    await session.flushSave();
    expect(fake.diskSidecars.get(a)).toMatchObject({ adjustments: { exposure: 0.8 } });
  });
});
