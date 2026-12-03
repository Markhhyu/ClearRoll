import { beforeEach, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog, FILTERS_DEFAULT, type Catalog } from '@shared/catalog';

const fake = vi.hoisted(() => ({ load: vi.fn(), save: vi.fn(), query: vi.fn(), native: true, opened: vi.fn() }));
vi.mock('../ports/catalog', () => ({
  catalogPort: () => ({
    supportsNativeQuery: () => fake.native,
    load: fake.load, save: fake.save, query: fake.query,
    thumbRead: async () => 'fixture-preview',
  }),
}));
vi.mock('../app/openCollection', () => ({ openCollectionFromLibrary: fake.opened }));

import {
  bootLibrary, libraryStore, openSelection, refreshCatalogBrowse, selectAll, selectRange, setFilters, setRating, visibleEntries,
} from './library';

let catalog: Catalog;
const byName = () => visibleEntries().map((entry) => entry.name);
const path = (name: string) => `/photos/${name}.ARW`;

beforeEach(async () => {
  fake.native = true;
  fake.query.mockReset();
  fake.save.mockReset().mockResolvedValue(undefined);
  fake.opened.mockReset();
  catalog = addImportedFiles(emptyCatalog(), '/photos', ['10', '2', '1'].map((name, i) => ({
    path: path(name), name: `${name}.ARW`, size: 1, mtime_ms: i,
  })), 1000).catalog;
  catalog.entries = catalog.entries.map((entry) => ({ ...entry, thumb: true, rating: 5 }));
  catalog.collections = [{ id: 'keep', name: 'Keep', paths: catalog.entries.map((entry) => entry.path.toLowerCase()), createdAt: 1 }];
  libraryStore.setState({ filters: { ...FILTERS_DEFAULT }, sort: { key: 'name', descending: false }, anchor: null, selection: [] });
  fake.load.mockResolvedValue(catalog);
  await bootLibrary();
});

it('uses bounded native pages and keeps the same global sort for grid, range, select all and editor', async () => {
  setFilters({ collectionId: 'keep', ratingMin: 3 });
  fake.query.mockResolvedValueOnce({ entries: [catalog.entries[0]!], nextCursor: path('10') })
    .mockResolvedValueOnce({ entries: catalog.entries.slice(1), nextCursor: null });
  await refreshCatalogBrowse();
  expect(fake.query.mock.calls).toEqual([
    [{ collectionId: 'keep', ratingMin: 3, limit: 500 }],
    [{ collectionId: 'keep', ratingMin: 3, limit: 500, after: path('10') }],
  ]);
  expect(byName()).toEqual(['1.ARW', '2.ARW', '10.ARW']);
  libraryStore.setState({ anchor: path('1') });
  selectRange(path('10'));
  expect(libraryStore.getState().selection).toEqual(['1', '2', '10'].map(path));
  selectAll();
  await openSelection();
  expect(fake.opened).toHaveBeenCalledWith('/photos', [
    expect.objectContaining({ path: path('1') }),
    expect.objectContaining({ path: path('2') }),
    expect.objectContaining({ path: path('10') }),
  ], path('1'), ['1', '2', '10'].map(path));
});

it('does not apply a stale query response over a rating edit waiting to be saved', async () => {
  setFilters({ ratingMin: 5 });
  let resolvePage!: (page: unknown) => void;
  fake.query.mockImplementation(() => new Promise((resolve) => { resolvePage = resolve; }));
  const browsing = refreshCatalogBrowse();
  let resolveSave!: () => void;
  fake.save.mockImplementation(() => new Promise<void>((resolve) => { resolveSave = resolve; }));
  const saving = setRating(2, [path('10')]);
  await Promise.resolve();
  resolvePage({ entries: catalog.entries, nextCursor: null });
  await browsing;
  expect(byName()).toEqual(['1.ARW', '2.ARW']);
  expect(libraryStore.getState().browseResult).toBeNull();
  resolveSave();
  await saving;
});

it('keeps local metadata and falls back for custom filters, missing collections and native errors', async () => {
  setFilters({ ratingMin: 3, search: '10' });
  await refreshCatalogBrowse();
  expect(fake.query).not.toHaveBeenCalled();
  expect(byName()).toEqual(['10.ARW']);
  setFilters({ search: '', collectionId: 'missing' });
  await refreshCatalogBrowse();
  expect(fake.query).not.toHaveBeenCalled();
  setFilters({ collectionId: null });
  fake.query.mockRejectedValue(new Error('old shell'));
  await refreshCatalogBrowse();
  expect(byName()).toEqual(['1.ARW', '2.ARW', '10.ARW']);
});
