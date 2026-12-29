// library-blocks.test.ts — catalogue workflows: collections, smart
// collections, metadata edits and batch "sync settings".

import type * as StocksModule from '@shared/stocks';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog, FILTERS_DEFAULT } from '@shared/catalog';
import { createLocalAdjustment } from '@shared/localAdjust';

const sidecars = new Map<string, unknown>();
const readSnapshot = vi.fn();
const failedWrites = new Set<string>();
const writes: { area: string; name: string; value: unknown }[] = [];

const { openCollection } = vi.hoisted(() => ({ openCollection: vi.fn(async () => {}) }));

vi.mock('../ports/packs', () => ({ packPort: () => ({
  profileRoots: async () => ['synthetic'],
  lut: async (ref: { id: string; version: string }) => ({ ...ref }),
}) }));
vi.mock('@shared/stocks', async (original) => {
  const stocks = await original<typeof StocksModule>();
  const data = await import('../../../assets/FilmStocks/StockCatalog.json');
  return { ...stocks, loadCatalog: async () => new stocks.StockCatalog(data.stocks) };
});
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
    sidecarSnapshot: readSnapshot.getMockImplementation() ? readSnapshot : undefined,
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
    readSnapshot.mockReset();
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

  it('rechecks only the anchor and retains the first-edit receipt of a fresh target', async () => {
    const [target, anchor] = libraryStore.getState().selection as [string, string];
    const token = { stamp: 'b-before-replacement', key: target, base: 'missing' };
    sidecars.set(anchor, { adjustments: { exposure: 1 } });
    readSnapshot.mockImplementation(async path => path === anchor
      ? { raw: sidecars.get(anchor), token: { stamp: 'anchor' } } : { raw: null, token });
    await syncDevelopSettings([target, anchor]);
    expect(readSnapshot.mock.calls).toEqual([[anchor, 'preview'], [target, 'edit'], [anchor, 'preview']]);
    expect(sidecars.get(target)).toMatchObject({ _spkRevision: token, adjustments: { exposure: 1 } });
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

  it('keeps unselected fields verbatim, including unrecognised masks and pack metadata', async () => {
    const [target, anchor] = libraryStore.getState().selection as [string, string];
    const local = [{ kind: 'future-mask', weight: 0.4 }, { ...createLocalAdjustment('linear'), custom: 9 }];
    const own = {
      adjustments: { local, exposure: -1, privateGrade: { enabled: true } },
      decode: { lensCorrection: true, privateDecode: 3 },
      params: { filmEdge: { custom: 'keep' } },
      packs: { extra: { data: 17 }, border: { id: 'custom', version: '1', extra: true } },
      geometry: { quarterTurns: 2 }, _spkRevision: { key: 'target', base: 'rev' },
    };
    sidecars.set(target, structuredClone(own));
    sidecars.set(anchor, { adjustments: { exposure: 1, local: [] } });
    await syncDevelopSettings([target, anchor]);
    expect(sidecars.get(target)).toMatchObject({ ...own, adjustments: { ...own.adjustments, exposure: 1 } });
  });

  it('updates only the active variant in place and preserves snapshots and unknown rows', async () => {
    const [target, anchor] = libraryStore.getState().selection as [string, string];
    const lut = { id: 'org.example.look', version: '2.0.0' };
    const lookLut = { ...lut, strength: 37 };
    const adjustments = { exposure: -1, local: [{ kind: 'future-mask' }] };
    const recipe = { processVersion: 2, adjustments, state: { processed: {} } };
    const active = { id: 'copy', name: 'Copy', extra: 9, recipe: { ...recipe, onlyHere: 8 } };
    const other = { id: 'other', name: 'Other', recipe: { ...recipe, other: 1 } };
    const duplicate = { id: 'other', recipe: { note: 'keep duplicate' } };
    const snapshots = [{ id: 'saved', name: 'Saved', variantId: 'copy', createdAt: '2026-12-01T00:00:00Z', recipe }];
    const variants = [other, null, { id: 'bad', recipe: false }, active, duplicate];
    const original = { ...recipe, activeVariantId: 'copy', variants, snapshots };
    sidecars.set(target, structuredClone(original));
    sidecars.set(anchor, { processVersion: 2, adjustments: { exposure: 1, lookLut } });
    await syncDevelopSettings([target, anchor]);
    const result = sidecars.get(target) as typeof original;
    const synced = { adjustments: { exposure: 1, lookLut }, packs: { lut }, state: { stale: {} } };
    expect(result).toMatchObject(synced);
    expect(result.variants[3]).toMatchObject({ ...active, recipe: { ...synced, onlyHere: 8, adjustments: { ...synced.adjustments, local: adjustments.local } } });
    expect(result.variants.filter((_, i) => i !== 3)).toEqual(variants.filter((_, i) => i !== 3));
    expect(result.snapshots).toEqual(snapshots);
    expect(result.activeVariantId).toBe('copy');

    sidecars.set(anchor, { processVersion: 2, adjustments: { exposure: 0 } });
    await syncDevelopSettings([target, anchor]);
    const cleared = sidecars.get(target) as typeof original;
    for (const saved of [cleared, (cleared.variants[3] as typeof active).recipe]) {
      expect(saved).not.toHaveProperty('packs.lut');
      expect(saved).not.toHaveProperty('adjustments.lookLut');
    }
  });

  it('refuses ambiguous active identifiers, even for a partially unreadable duplicate', async () => {
    const [target, anchor] = libraryStore.getState().selection as [string, string];
    sidecars.set(anchor, { adjustments: { exposure: 1 } });
    for (const recipe of [false, { adjustments: { exposure: -1 } }]) {
      const original = { activeVariantId: 'copy', variants: [{ id: 'copy', recipe: {} }, { id: 'copy', recipe }] };
      sidecars.set(target, original);
      await syncDevelopSettings([target, anchor]);
      expect(sidecars.get(target)).toBe(original);
      expect(libraryStore.getState().error).toBeTruthy();
    }
  });

  it('refuses malformed anchor documents before decoding defaults', async () => {
    const [target, anchor] = libraryStore.getState().selection as [string, string];
    const original = { adjustments: { exposure: 1 } };
    sidecars.set(target, original);
    for (const bad of [[], 1, true, 'invalid']) {
      sidecars.set(anchor, bad);
      await syncDevelopSettings([target, anchor]);
      expect(sidecars.get(target)).toBe(original);
      expect(libraryStore.getState().error).toBeTruthy();
    }
  });

  it('keeps a PV2 look when syncing a legacy grade and updates the default variant', async () => {
    const [target, anchor] = libraryStore.getState().selection as [string, string];
    const lut = { id: 'org.example.look', version: '1.0.0' };
    const lookLut = { ...lut, strength: 0 };
    const recipe = { processVersion: 2, adjustments: { lookLut }, packs: { lut }, placementNeedsFit: true };
    sidecars.set(target, { ...recipe, variants: [{ id: 'first', recipe }] });
    sidecars.set(anchor, { adjustments: { exposure: 0.4 } });
    await syncDevelopSettings([target, anchor]);
    const saved = sidecars.get(target) as { variants: { recipe: unknown }[] };
    expect(saved).toMatchObject({ activeVariantId: 'first' });
    for (const row of [saved, saved.variants[0]?.recipe]) {
      expect(row).toMatchObject({ processVersion: 2, adjustments: { lookLut, exposure: 0.4 }, packs: { lut } });
      expect(row).not.toHaveProperty('placementNeedsFit');
    }
  });

  it('does not redirect a write to another variant when the active recipe is unreadable', async () => {
    const [target, anchor] = libraryStore.getState().selection as [string, string];
    const original = { activeVariantId: 'broken', variants: [{ id: 'first', recipe: {} }, { id: 'broken', recipe: false }] };
    sidecars.set(target, structuredClone(original));
    sidecars.set(anchor, { adjustments: { exposure: 1 } });
    await syncDevelopSettings([target, anchor]);
    expect(sidecars.get(target)).toEqual(original);
    expect(libraryStore.getState().error).toContain('a.ARW');
  });

  it('leaves an unsupported active recipe intact and continues to the next target', async () => {
    const [target, valid, anchor] = libraryStore.getState().catalog.entries.map((entry) => entry.path) as [string, string, string];
    const future = { activeVariantId: 'v', variants: [{ id: 'v', recipe: { schemaVersion: 99 } }] };
    sidecars.set(target, structuredClone(future));
    sidecars.set(anchor, { adjustments: { contrast: 10 } });
    await syncDevelopSettings([target, valid, anchor]);
    expect(sidecars.get(target)).toEqual(future);
    expect(libraryStore.getState().error).toContain('a.ARW');
    expect(sidecars.get(valid)).toMatchObject({ adjustments: { contrast: 10 } });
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
