// library-blocks.test.ts — catalogue workflows: collections, smart
// collections, metadata edits and batch "sync settings".

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog, FILTERS_DEFAULT } from '@shared/catalog';
import { createLocalAdjustment } from '@shared/localAdjust';

const sidecars = new Map<string, unknown>();
const failedWrites = new Set<string>();
const writes: { area: string; name: string; value: unknown }[] = [];

const { openCollection } = vi.hoisted(() => ({ openCollection: vi.fn(async () => {}) }));

vi.mock('../app/openCollection', () => ({ openCollectionFromLibrary: openCollection }));
vi.mock('../ports/host', () => ({
  hostPort: () => ({ state: async () => ({ phase: 'ready', hello: { process_versions: [1, 2] } }) }),
}));
vi.mock('../host/client', () => ({ host: () => ({}) }));
vi.mock('../platform', () => ({
  baseName: (path: string) => path.split(/[\\\\/]/).pop() ?? path,
  platform: () => ({
    kind: 'browser',
    storeRead: async (area: string, name: string) => writes.find((w) => w.area === area && w.name === name)?.value ?? null,
    storeWrite: async (area: string, name: string, value: unknown) => {
      writes.push({ area, name, value });
    },
    sidecarLoad: async (path: string) => sidecars.get(path) ?? null,
    sidecarSave: async (path: string, value: unknown) => {
      if (failedWrites.has(path)) throw new Error('Permission denied');
      sidecars.set(path, value);
      return `${path}.json`;
    },
    catalogThumbSave: async (path: string) => path,
    catalogThumbRead: async () => null,
    catalogThumbRemove: async () => undefined,
  }),
}));

import {
  addSelectionToCollection,
  clearSelection,
  createCollectionFromSelection,
  createSmartCollectionFromFilters,
  libraryStore,
  setEntryMetadata,
  setFilters,
  setRating,
  showAllPhotographs,
  showSmartCollection,
  syncDevelopSettings,
  visibleEntries,
} from './library';

function seed() {
  const imported = addImportedFiles(
    emptyCatalog(),
    'D:\\\\Photos',
    [
      { path: 'D:\\\\Photos\\\\a.ARW', name: 'a.ARW', size: 10, mtime_ms: 1 },
      { path: 'D:\\\\Photos\\\\b.ARW', name: 'b.ARW', size: 11, mtime_ms: 2 },
      { path: 'D:\\\\Photos\\\\c.ARW', name: 'c.ARW', size: 12, mtime_ms: 3 },
    ],
    1000,
  );
  libraryStore.setState({
    catalog: imported.catalog,
    filters: { ...FILTERS_DEFAULT },
    selection: ['D:\\\\Photos\\\\a.ARW', 'D:\\\\Photos\\\\b.ARW'],
    anchor: 'D:\\\\Photos\\\\b.ARW',
    sort: { key: 'name', descending: false },
    ready: true,
    open: true,
    error: null,
  });
  return imported.catalog.entries;
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('library collections', () => {
  beforeEach(() => {
    sidecars.clear();
    failedWrites.clear();
    writes.length = 0;
    seed();
  });

  it('creates a collection from the selection and scopes the grid to it', async () => {
    await createCollectionFromSelection('Keepers');
    const state = libraryStore.getState();
    expect(state.catalog.collections).toHaveLength(1);
    expect(state.catalog.collections[0]?.name).toBe('Keepers');
    expect(state.filters.collectionId).toBe(state.catalog.collections[0]?.id);
    expect(visibleEntries().map((e) => e.name)).toEqual(['a.ARW', 'b.ARW']);
    // Adding the third photo widens the collection, not the grid.
    addSelectionToCollection(state.catalog.collections[0]!.id, ['D:\\\\Photos\\\\c.ARW']);
    await flush();
    expect(libraryStore.getState().catalog.collections[0]?.paths).toContain('d:\\\\photos\\\\c.arw');
    expect(visibleEntries()).toHaveLength(3);
  });

  it('saves the current filters as a smart collection and resolves it', async () => {
    await setRating(5, ['D:\\\\Photos\\\\b.ARW']);
    setFilters({ ratingMin: 5 });
    await createSmartCollectionFromFilters('Five stars');
    const state = libraryStore.getState();
    const smart = state.catalog.smartCollections[0]!;
    expect(state.filters.smartId).toBe(smart.id);
    showSmartCollection(smart.id);
    expect(visibleEntries().map((e) => e.name)).toEqual(['b.ARW']);
    setFilters({ ratingMin: 0 });
    showAllPhotographs();
    expect(visibleEntries()).toHaveLength(3);
  });

  it('syncs develop settings from the anchor to the other selected photos', async () => {
    const [target, anchor] = libraryStore.getState().selection as [string, string];
    const ownEdits = {
      _spkRevision: { key: 'target', base: 'target-revision' },
      geometry: { crop: { x: 0.2, y: 0.1, width: 0.6, height: 0.8 } },
      adjustments: { localAdjustments: [{ kind: 'radial', cx: 0.2 }] },
      retouch: [{ id: 'target-stroke' }],
      state: { processed: {} },
      packs: { film: { id: 'old-film', version: '1.0.0' }, border: { id: 'border', version: '1.0.0' } },
    };
    sidecars.set(target, ownEdits);
    sidecars.set(anchor, {
      _spkRevision: { key: 'anchor', base: 'anchor-revision' },
      params: { filmStock: 'kodak_ektar_100', printBrightnessStops: 0.5 },
      packs: { film: { id: 'new-film', version: '2.0.0' } },
      retouch: [{ id: 'anchor-stroke' }],
    });
    await syncDevelopSettings([target, anchor]);
    expect(sidecars.get(target)).toMatchObject({
      ...ownEdits,
      params: { filmStock: 'kodak_ektar_100', printBrightnessStops: 0.5 },
      state: { stale: {} },
      packs: { ...ownEdits.packs, film: { id: 'new-film', version: '2.0.0' } },
    });
    expect(libraryStore.getState().catalog.entries.find((e) => e.name === 'a.ARW')?.edited).toBe(true);
    expect(libraryStore.getState().busy).toBeNull();
  });

  it('syncs HSL across versions and pins a look only on PV2 targets', async () => {
    const [pv1, pv2, anchor] = libraryStore.getState().catalog.entries.map((entry) => entry.path) as [string, string, string];
    const lut = { id: 'org.example.look', version: '2.0.0' };
    const lookLut = { ...lut, strength: 37 };
    const hsl = { sat: [1, 2, 3, 4, -5, -6, -7, -8] };
    sidecars.set(anchor, { processVersion: 2, adjustments: { hsl, lookLut } });
    sidecars.set(pv1, { processVersion: 1 });
    sidecars.set(pv2, { processVersion: 2 });
    await syncDevelopSettings([pv1, pv2, anchor]);
    expect(sidecars.get(pv2)).toMatchObject({ processVersion: 2, adjustments: { hsl, lookLut }, packs: { lut } });
    expect(sidecars.get(pv1)).toMatchObject({ processVersion: 1, adjustments: { hsl } });
    expect(sidecars.get(pv1)).not.toHaveProperty('packs.lut');
    expect(sidecars.get(pv1)).not.toHaveProperty('adjustments.lookLut', lookLut);
  });

  it('syncs global postGrade adjustments while preserving target local masks and skipping future schemaVersion sidecars', async () => {
    const [target, futureTarget, anchor] = libraryStore.getState().catalog.entries.map((entry) => entry.path) as [string, string, string];
    const targetMask = [{ ...createLocalAdjustment('linear'), id: 'keep-mask', exposure: -0.4 }];
    sidecars.set(target, {
      schemaVersion: 3,
      adjustments: { exposure: 0, contrast: 0, local: targetMask },
    });
    const futureDoc = { schemaVersion: 4, futureFeature: true, params: { filmStock: 'kodak_portra_400' } };
    sidecars.set(futureTarget, futureDoc);
    sidecars.set(anchor, {
      schemaVersion: 3,
      params: { filmStock: 'kodak_ektar_100' },
      adjustments: { exposure: 1.2, contrast: 18, local: [{ ...createLocalAdjustment('radial'), id: 'anchor-mask', exposure: 1 }] },
    });

    await syncDevelopSettings([target, futureTarget, anchor]);

    expect(sidecars.get(target)).toMatchObject({
      params: { filmStock: 'kodak_ektar_100' },
      adjustments: { exposure: 1.2, contrast: 18, local: targetMask },
    });
    expect(sidecars.get(futureTarget)).toEqual(futureDoc);
    expect(libraryStore.getState().error).toContain('b.ARW');
  });

  it('reports failed writes and only marks the successful targets edited', async () => {
    const [failed, anchor, saved] = libraryStore.getState().catalog.entries.map((entry) => entry.path) as [string, string, string];
    sidecars.set(anchor, { params: { filmStock: 'kodak_ektar_100' } });
    failedWrites.add(failed);
    await syncDevelopSettings([failed, saved, anchor]);
    expect(sidecars.get(failed)).toBeUndefined();
    expect(sidecars.get(saved)).toMatchObject({ params: { filmStock: 'kodak_ektar_100' } });
    expect(libraryStore.getState().catalog.entries.map((entry) => Boolean(entry.edited))).toEqual([false, false, true]);
    expect(libraryStore.getState().error).toContain('a.ARW');
    expect(libraryStore.getState().busy).toBeNull();
  });

  it('reports when the anchor has no saved edits', async () => {
    await syncDevelopSettings(['D:\\\\Photos\\\\a.ARW', 'D:\\\\Photos\\\\b.ARW']);
    expect(libraryStore.getState().error).toContain('no saved edits');
    expect(sidecars.size).toBe(0);
  });

  it('edits title, caption and keywords without touching the original path', async () => {
    await setEntryMetadata('D:\\\\Photos\\\\a.ARW', { title: 'Rooftop', caption: 'Dusk', keywords: ['city', ' city ', ''] });
    const entry = libraryStore.getState().catalog.entries.find((e) => e.name === 'a.ARW')!;
    expect(entry.title).toBe('Rooftop');
    expect(entry.caption).toBe('Dusk');
    expect(entry.keywords).toEqual(['city']);
    expect(entry.path).toBe('D:\\\\Photos\\\\a.ARW');
    clearSelection();
    expect(libraryStore.getState().selection).toEqual([]);
  });
});
