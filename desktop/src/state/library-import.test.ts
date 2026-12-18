// @vitest-environment jsdom
// library-import.test.ts — folder imports pick the render pool for previews
// and report files whose preview could not be read.

import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { FileMetadata } from '@shared/protocol';

const m = vi.hoisted(() => {
  const picture = () => ({ width: 2, height: 1, data: new Uint8Array(8), format: 'rgba8' as const, colorSpace: 'sRGB' });
  return {
    poolThumb: vi.fn(async () => picture()),
    poolProbe: vi.fn(async () => ({ metadata: {} })),
    hostThumb: vi.fn(async () => picture()),
    hostProbe: vi.fn(async () => ({ metadata: {} as FileMetadata })),
    poolEnsure: vi.fn(async () => ({ workers: 3 })),
    poolShutdown: vi.fn(async () => {}),
  };
});

vi.mock('../ports/host', () => ({ hostPort: () => ({ thumbnail: m.hostThumb, probe: m.hostProbe }) }));
vi.mock('../ports/pool', () => ({
  poolPort: () => ({ maxWorkers: 4, available: () => true, ensure: m.poolEnsure, shutdown: m.poolShutdown, thumbnail: m.poolThumb, probe: m.poolProbe }),
}));
vi.mock('../app/openCollection', () => ({ openCollectionFromLibrary: vi.fn(async () => {}) }));

let expanded: { path: string; name: string; size: number; mtime_ms: number }[] = [];

vi.mock('../platform', () => ({
  baseName: (path: string) => path.split(/[\\/]/).pop() ?? path,
  platform: () => ({
    kind: 'browser',
    expandPaths: async () => expanded,
    storeRead: async () => null,
    storeWrite: async () => {},
    log: () => {},
    catalogThumbSave: async (path: string) => path,
    catalogThumbRead: async () => null,
    catalogThumbRemove: async () => undefined,
  }),
}));

import { importPaths, importSampleFiles, libraryStore, saveProject, assignProjectPhotos, visibleEntries } from './library';

function filesFor(n: number, folder = 'D:\\Photos') {
  return Array.from({ length: n }, (_, i) => ({
    path: `${folder}\\p${i}.ARW`, name: `p${i}.ARW`, size: 100 + i, mtime_ms: i,
  }));
}

describe('importPaths previews', () => {
  beforeEach(() => {
    m.hostThumb.mockClear();
    m.poolThumb.mockClear();
    m.poolEnsure.mockClear();
    m.poolShutdown.mockClear();
  });

  it('links expanded files and existing originals to an explicit shot only, with no sticky target', async () => {
    expanded = filesFor(2, 'D:/Project');
    await importPaths([expanded[0]!.path]);
    const id = await saveProject('Afternoon', 'Blue desks', [{ title: 'Wide' }, { title: 'Portrait' }]);
    const current = () => libraryStore.getState().catalog.collections.find((c) => c.id === id)!;
    const [wide, portrait] = current().project!.shots;
    await importPaths(['D:/Project'], 'all', { projectId: id!, shotId: wide!.id });
    expect(current().paths).toHaveLength(2);
    await assignProjectPhotos({ projectId: id!, shotId: portrait!.id }, [expanded[1]!.path]);
    expect(current().project!.shots.map((s) => s.paths.length)).toEqual([1, 1]);
    expect(await saveProject('Afternoon', 'Updated', [wide!], id!)).toBeNull();
    await saveProject('Afternoon', 'Updated', [wide!, { ...portrait!, title: 'Close' }], id!);
    expect(current().project!.shots[1]?.paths).toEqual([expanded[1]!.path.toLowerCase()]);
    expanded = filesFor(2, 'D:/Unrelated');
    await importPaths(['D:/Unrelated']);
    expect(current().paths).toHaveLength(2);
  });

  it('publishes sample imports only as references and keeps the current folder and selection', async () => {
    expanded = filesFor(1, 'D:/Originals');
    await importPaths(['D:/Originals']);
    const { filters, selection, anchor } = libraryStore.getState();
    expanded = filesFor(2, 'D:/References');
    const paths = expanded.map(f => f.path);
    const leaked: string[] = [];
    const stop = libraryStore.subscribe(state => {
      for (const e of state.catalog.entries) if (paths.includes(e.path) && !e.sample) leaked.push(e.path);
    });
    try {
      expect(await importSampleFiles(paths)).toEqual(paths);
      expect(await importSampleFiles(paths)).toEqual(paths);
    } finally { stop(); }
    expect(leaked).toEqual([]);
    expect(libraryStore.getState()).toMatchObject({ filters, selection, anchor });
    expect(visibleEntries().map(e => e.path)).toEqual(selection);
    expect(libraryStore.getState().persistedCatalog?.entries.filter(e => e.sample)).toHaveLength(2);
  });

  it('keeps small imports on the interactive host', async () => {
    expanded = filesFor(3);
    await importPaths(['D:\\Photos']);
    expect(m.poolEnsure).not.toHaveBeenCalled();
    expect(m.hostThumb).toHaveBeenCalledTimes(3);
    // jsdom has no 2D canvas: every preview falls back to "unreadable" and is
    // reported rather than silently dropped.
    expect(libraryStore.getState().failures).toHaveLength(3);
    expect(libraryStore.getState().busy).toBeNull();
  });

  it('uses the ordinary thumbnail path for JPEG, and the embedded preview for RAW', async () => {
    expanded = filesFor(2, 'D:/Mixed').map((file, i) => ({ ...file, path: i ? 'D:/Mixed/b.JPG' : 'D:/Mixed/a.ARW' }));
    await importPaths(['D:/Mixed']);
    expect(m.hostThumb).toHaveBeenCalledWith('D:/Mixed/b.JPG', 512, false);
    expect(m.hostThumb).toHaveBeenCalledWith('D:/Mixed/a.ARW', 512, true);
  });

  it('retains shooting metadata even when an embedded preview is unavailable', async () => {
    expanded = filesFor(1, 'D:/Metadata');
    m.hostThumb.mockRejectedValueOnce(new Error('No embedded preview'));
    m.hostProbe.mockResolvedValueOnce({ metadata: {
      make: 'Sony', model: 'ILCE-7M4', lens: 'FE 35mm F1.4 GM', iso: 800,
      focal_mm: 35, aperture: 2.8, shutter_s: 1 / 250, datetime_original: '2026:12:10 14:30:00',
    } });
    await importPaths(['D:/Metadata']);
    expect(libraryStore.getState().catalog.entries.find((entry) => entry.folder === 'D:/Metadata')).toMatchObject({
      capturedAt: '2026:12:10 14:30:00', thumb: false,
      shooting: { camera: 'Sony ILCE-7M4', lens: 'FE 35mm F1.4 GM', iso: 800,
        focalMm: 35, aperture: 2.8, shutterSeconds: 1 / 250, fileFormat: 'ARW' },
    });
  });

  it('backfills a reimported catalogue entry without discarding marks or making a new preview', async () => {
    expanded = filesFor(1, 'D:/Legacy');
    await importPaths(['D:/Legacy']);
    const path = expanded[0]!.path;
    libraryStore.setState((s) => ({ catalog: { ...s.catalog, entries: s.catalog.entries.map((entry) =>
      entry.path === path ? { ...entry, shooting: undefined, thumb: true, rating: 5, title: 'Keep' } : entry) } }));
    m.hostThumb.mockClear();
    m.hostProbe.mockResolvedValueOnce({ metadata: { lens: 'Legacy lens', iso: 400 } });
    await importPaths(['D:/Legacy']);
    expect(m.hostThumb).not.toHaveBeenCalled();
    const entries = libraryStore.getState().catalog.entries.filter((entry) => entry.path === path);
    expect(entries).toHaveLength(1);
    expect(entries[0]).toMatchObject({
      rating: 5, title: 'Keep', thumb: true, shooting: { lens: 'Legacy lens', iso: 400 },
    });
  });

  it('filters before catalog insertion and preview generation, including mixed-case JPEG extensions', async () => {
    const folder = 'D:/Filter';
    expanded = ['a.ArW', 'a.JpG', 'b.JPEG', 'scan.tif'].map((name) => ({ path: folder + '/' + name, name, size: 10, mtime_ms: 1 }));
    await importPaths([folder], 'jpeg');
    expect(libraryStore.getState().catalog.entries.filter((e) => e.folder === folder).map((e) => e.name)).toEqual(['a.JpG', 'b.JPEG']);
    expect(m.hostThumb).toHaveBeenCalledTimes(2);
    m.hostThumb.mockClear();
    await importPaths([folder], 'raw');
    expect(m.hostThumb).toHaveBeenCalledTimes(1);
    expect(m.hostThumb).toHaveBeenCalledWith('D:/Filter/a.ArW', 512, true);
    m.hostThumb.mockClear();
    expanded = [];
    await importPaths([folder], 'raw');
    expect(m.hostThumb).not.toHaveBeenCalled();
    expect(libraryStore.getState().error).toBeTruthy();
  });

  it('runs folder-sized imports through the pool and always stops it', async () => {
    expanded = [...filesFor(8, 'D:\\Batch'), { path: 'D:\\Batch\\scan.JPG', name: 'scan.JPG', size: 200, mtime_ms: 2 }];
    await importPaths(['D:\\Batch']);
    expect(m.poolEnsure).toHaveBeenCalledTimes(1);
    expect((m.poolEnsure.mock.calls[0] as unknown as [number] | undefined)?.[0]).toBeGreaterThanOrEqual(2);
    expect(m.poolThumb).toHaveBeenCalledWith(expect.any(Number), 'D:\\Batch\\scan.JPG', 512, false);
    expect(m.poolThumb).toHaveBeenCalledWith(expect.any(Number), 'D:\\Batch\\p0.ARW', 512, true);
    expect(m.hostThumb).not.toHaveBeenCalled();
    expect(m.poolShutdown).toHaveBeenCalledTimes(1);
  });
});
