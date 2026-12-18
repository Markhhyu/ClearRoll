import { beforeEach, expect, it, vi } from 'vitest';
import { addImportedFiles, createSmartCollection, emptyCatalog, FILTERS_DEFAULT, type Catalog } from '@shared/catalog';

const fake = vi.hoisted(() => ({ load: vi.fn(), save: vi.fn(), query: vi.fn(), thumbRead: vi.fn(), opened: vi.fn() }));
vi.mock('../ports/catalog', () => ({
  catalogPort: () => ({
    supportsNativeQuery: () => false,
    load: fake.load, save: fake.save, query: fake.query, thumbRead: fake.thumbRead,
  }),
}));
vi.mock('../app/openCollection', () => ({ openCollectionFromLibrary: fake.opened }));

import { bootLibrary, libraryStore, setFilters, setLibraryOpen, showAllPhotographs, showCollection, showFolder } from './library';
import { settingsStore } from './settings';

let catalog: Catalog;

function seed(): Catalog {
  let next = addImportedFiles(emptyCatalog(), '/older',
    [{ path: '/older/a.ARW', name: 'a.ARW', size: 1, mtime_ms: 1 }], 1000).catalog;
  next = addImportedFiles(next, '/newer',
    [{ path: '/newer/b.ARW', name: 'b.ARW', size: 1, mtime_ms: 1 }], 2000).catalog;
  next = { ...next, collections: [{ id: 'c1', name: 'Keep', paths: ['/older/a.arw'], createdAt: 1 }] };
  return createSmartCollection(next, 'Five stars', { ...FILTERS_DEFAULT, ratingMin: 5 }).catalog;
}

beforeEach(async () => {
  vi.clearAllMocks();
  settingsStore.getState().set('libraryScope', '');
  libraryStore.setState({ filters: { ...FILTERS_DEFAULT }, catalog: emptyCatalog(), persistedCatalog: null, open: false, ready: false });
  catalog = seed();
  fake.load.mockResolvedValue(catalog);
  fake.save.mockResolvedValue(undefined);
  fake.thumbRead.mockResolvedValue(null);
  await bootLibrary();
});

it('opens the folder imported most recently when no scope was saved', () => {
  expect(libraryStore.getState().filters.folder).toBe('/newer');
  expect(libraryStore.getState().filters.collectionId).toBeNull();
});

it('skips a sample-only folder even when it is both saved and the newest import', async () => {
  catalog.entries[1]!.sample = { id: 'ref', tags: [], projects: [] };
  settingsStore.getState().set('libraryScope', 'folder:/newer');
  await bootLibrary();
  expect(libraryStore.getState().filters.folder).toBe('/older');
});

it('restores the saved folder instead of All Photographs', async () => {
  settingsStore.getState().set('libraryScope', 'folder:/older');
  await bootLibrary();
  expect(libraryStore.getState().filters.folder).toBe('/older');
});

it('restores a saved collection and falls back when it no longer exists', async () => {
  settingsStore.getState().set('libraryScope', 'collection:c1');
  await bootLibrary();
  expect(libraryStore.getState().filters.collectionId).toBe('c1');
  expect(libraryStore.getState().filters.folder).toBeNull();
  settingsStore.getState().set('libraryScope', 'folder:/deleted');
  await bootLibrary();
  expect(libraryStore.getState().filters.folder).toBe('/newer');
});

it('persists every scope choice, including All Photographs', () => {
  showFolder('/older');
  expect(settingsStore.getState().libraryScope).toBe('folder:/older');
  showCollection('c1');
  expect(settingsStore.getState().libraryScope).toBe('collection:c1');
  showAllPhotographs();
  expect(settingsStore.getState().libraryScope).toBe('all');
  setFilters({ folder: '/newer' });
  expect(settingsStore.getState().libraryScope).toBe('folder:/newer');
});

it('returns to the saved group when the editor hands the library back', () => {
  settingsStore.getState().set('libraryScope', 'folder:/older');
  libraryStore.setState({ open: false, filters: { ...FILTERS_DEFAULT } });
  setLibraryOpen(true);
  expect(libraryStore.getState().open).toBe(true);
  expect(libraryStore.getState().filters.folder).toBe('/older');
});

it('respects an explicit All Photographs choice within the session', () => {
  settingsStore.getState().set('libraryScope', 'all');
  libraryStore.setState({ open: false, filters: { ...FILTERS_DEFAULT } });
  setLibraryOpen(true);
  expect(libraryStore.getState().filters.folder).toBeNull();
  expect(libraryStore.getState().filters.collectionId).toBeNull();
});
