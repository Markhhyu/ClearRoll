import { beforeEach, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog, FILTERS_DEFAULT, type Catalog } from '@shared/catalog';

const fake = vi.hoisted(() => ({
  load: vi.fn(), save: vi.fn(), query: vi.fn(), thumbRead: vi.fn(), thumbnail: vi.fn(),
  native: true, opened: vi.fn(),
}));
vi.mock('../ports/catalog', () => ({
  catalogPort: () => ({
    supportsNativeQuery: () => fake.native,
    load: fake.load, save: fake.save, query: fake.query,
    thumbRead: fake.thumbRead,
  }),
}));
vi.mock('../app/openCollection', () => ({ openCollectionFromLibrary: fake.opened }));
vi.mock('../ports/host', () => ({ hostPort: () => ({ thumbnail: fake.thumbnail }) }));

import {
  bootLibrary, changeSamples, libraryStore, loadVisibleThumbnails, openSelection, refreshCatalogBrowse, selectAll, selectRange, setFilters, setRating, showAllPhotographs, visibleEntries,
} from './library';

let catalog: Catalog;
const byName = () => visibleEntries().map((entry) => entry.name);
const path = (name: string) => `/photos/${name}.ARW`;

beforeEach(async () => {
  fake.native = true;
  fake.query.mockReset();
  fake.thumbRead.mockReset().mockResolvedValue('fixture-preview');
  fake.thumbnail.mockReset().mockRejectedValue(new Error('No preview'));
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
  // These cases exercise filters, not the boot scope; start from All Photographs.
  showAllPhotographs();
});

it('keeps references out of search, native results, selection and editor even in a shared folder', async () => {
  libraryStore.setState({ anchor: path('2'), selection: [path('1'), path('2')], referencePath: path('2') });
  await changeSamples([path('2')], { action: 'add' });
  expect(byName()).toEqual(['1.ARW', '10.ARW']);
  expect(libraryStore.getState()).toMatchObject({ selection: [path('1')], anchor: path('1'), referencePath: null });
  setFilters({ search: '2.ARW' });
  expect(visibleEntries()).toEqual([]);
  await openSelection([path('2')]);
  expect(fake.opened).not.toHaveBeenCalled();
  setFilters({ search: '', folder: '/photos', ratingMin: 5 });
  fake.query.mockResolvedValueOnce({ entries: catalog.entries, nextCursor: null });
  await refreshCatalogBrowse();
  expect(fake.query).toHaveBeenCalledOnce();
  expect(byName()).toEqual(['1.ARW', '10.ARW']);
  selectAll();
  expect(libraryStore.getState().selection).toEqual(['1', '10'].map(path));
  await changeSamples([path('2')], { action: 'remove' });
  expect(byName()).toEqual(['1.ARW', '2.ARW', '10.ARW']);
});

it('preserves explicitly assigned shot sources without carrying references back into All Photographs', async () => {
  const source = path('2').toLowerCase();
  catalog.collections.push({ id: 'shoot', name: 'Shoot', paths: [source], createdAt: 1,
    project: { brief: '', shots: [{ id: 's', title: 'Portrait', paths: [source] }], outputs: [] } });
  catalog.smartCollections.push({ id: 'stars', name: 'Stars', filters: { ...FILTERS_DEFAULT, ratingMin: 5 }, createdAt: 1 });
  await changeSamples([path('2')], { action: 'add' });
  setFilters({ collectionId: 'keep' });
  expect(byName()).toEqual(['1.ARW', '10.ARW']);
  setFilters({ collectionId: null, smartId: 'stars' });
  expect(byName()).toEqual(['1.ARW', '10.ARW']);
  setFilters({ collectionId: 'shoot', smartId: null });
  expect(byName()).toEqual(['2.ARW']);
  selectAll();
  showAllPhotographs();
  expect(libraryStore.getState().selection).toEqual([]);
  expect(byName()).toEqual(['1.ARW', '10.ARW']);
});

it('opens a saved catalog without reading JPEGs until the viewport requests them', async () => {
  expect(libraryStore.getState().ready).toBe(true);
  expect(fake.thumbRead).not.toHaveBeenCalled();
  const first = catalog.entries[0]!;
  loadVisibleThumbnails([first]);
  await vi.waitFor(() => expect(libraryStore.getState().thumbs[first.path]).toContain('fixture-preview'));
  expect(fake.thumbRead.mock.calls).toEqual([[first.path]]);
  loadVisibleThumbnails([]);
});

it('replaces queued viewport work without publishing obsolete reads', async () => {
  const entries = Array.from({ length: 5 }, (_, index) => ({ ...catalog.entries[0]!, path: path(`row-${index}`) }));
  const settle: ((value: string) => void)[] = [];
  fake.thumbRead.mockImplementation(() => new Promise<string>((resolve) => settle.push(resolve)));
  loadVisibleThumbnails(entries.slice(0, 4));
  expect(fake.thumbRead.mock.calls).toEqual(entries.slice(0, 3).map(({ path }) => [path]));
  loadVisibleThumbnails(entries.slice(4));
  settle[0]!('obsolete');
  await vi.waitFor(() => expect(fake.thumbRead).toHaveBeenLastCalledWith(entries[4]!.path));
  for (const resolve of settle.slice(1)) resolve('fixture-preview');
  await vi.waitFor(() => expect(Object.keys(libraryStore.getState().thumbs)).toEqual([entries[4]!.path]));
  expect(fake.thumbRead).toHaveBeenCalledTimes(4);
  loadVisibleThumbnails([]);
});

it('limits preview generation to the requested viewport in a 10,000-entry cold catalog', async () => {
  const entries = Array.from({ length: 10_000 }, (_, index) => ({
    ...catalog.entries[0]!, path: path(`cold-${index}`), thumb: false,
  }));
  fake.load.mockResolvedValue({ ...catalog, entries });
  fake.thumbRead.mockResolvedValue(null);
  await bootLibrary();
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(fake.thumbnail).not.toHaveBeenCalled();
  loadVisibleThumbnails(entries.slice(20, 24));
  await vi.waitFor(() => expect(fake.thumbnail).toHaveBeenCalledTimes(4));
  expect(fake.thumbnail.mock.calls.map(([photo]) => photo)).toEqual(entries.slice(20, 24).map((entry) => entry.path));
  loadVisibleThumbnails([]);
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
  expect(libraryStore.getState()).toMatchObject({ anchor: path('10'), rangeOrigin: path('1') });
  selectAll();
  expect(libraryStore.getState()).toMatchObject({ anchor: path('10'), rangeOrigin: path('1') });
  await openSelection();
  expect(fake.opened).toHaveBeenCalledWith('/photos', [
    expect.objectContaining({ path: path('1') }),
    expect.objectContaining({ path: path('2') }),
    expect.objectContaining({ path: path('10') }),
  ], path('10'), ['1', '2', '10'].map(path));
});

it('starts on the first visible photo when select-all has no previous focus', async () => {
  libraryStore.setState({ selection: [], anchor: null, rangeOrigin: null });
  selectAll();
  expect(libraryStore.getState().anchor).toBe(path('1'));
  await openSelection();
  expect(fake.opened).toHaveBeenCalledWith('/photos', expect.any(Array), path('1'), ['1', '2', '10'].map(path));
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
