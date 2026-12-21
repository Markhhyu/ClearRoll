// Returning from the Library to the already-open photograph preserves the
// active engine session unless the on-disk sidecar changed underneath it.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { HelloResult, HostState } from '@shared/protocol';
import type * as StocksModule from '@shared/stocks';
import type * as SessionModule from './session';
import { StockCatalog } from '@shared/stocks';
import type { FileEntry } from '../platform';

const fake = vi.hoisted(() => ({
  loadCatalog: vi.fn(),
  state: vi.fn(),
  diskSidecars: new Map<string, unknown>(),
  open: vi.fn(async () => ({ session: 's1', width: 6, height: 4, kind: 'raw', metadata: { orientation: 1 } })),
  close: vi.fn(async () => {}),
}));

vi.mock('@shared/stocks', async (original) => ({ ...(await original<typeof StocksModule>()), loadCatalog: fake.loadCatalog }));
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
    sidecarLoad: async (path: string) => fake.diskSidecars.get(path) ?? null,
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

    const { thumbs } = await import('./thumbs');
    const expanded = makeEntries(['a', 'b', 'c']);
    const status = session.sessionStore.getState().status;
    await session.openCollection('/photos/roll', expanded, '/photos/roll/a.ARW', ['/photos/roll/a.ARW', '/photos/roll/c.ARW']);
    expect(session.sessionStore.getState().status).toBe(status);
    expect(fake.open).toHaveBeenCalledTimes(1);
    expect(fake.close).not.toHaveBeenCalled();
    expect(session.sessionStore.getState().engineSession).toBe('s1');
    expect(session.sessionStore.getState().frames.map((f) => f.path)).toEqual(expanded.map((e) => e.path));
    expect(session.sessionStore.getState().picked).toEqual(['/photos/roll/a.ARW', '/photos/roll/c.ARW']);
    await vi.advanceTimersByTimeAsync(2000);
    expect(thumbs.snapshot().paused).toBe(false);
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
