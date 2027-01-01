import { beforeEach, describe, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog } from '@shared/catalog';

const m = vi.hoisted(() => ({
  invoke: vi.fn(), native: true,
  storeRead: vi.fn(), storeWrite: vi.fn(),
}));
vi.mock('@tauri-apps/api/core', () => ({ invoke: m.invoke }));
vi.mock('../../host/transport', () => ({ inTauri: () => m.native }));
vi.mock('../../platform', () => ({ platform: () => ({
  storeRead: m.storeRead, storeWrite: m.storeWrite,
  catalogThumbSave: vi.fn(), catalogThumbRead: vi.fn(), catalogThumbRemove: vi.fn(),
}) }));
import { createSqliteCatalogPort } from './sqliteCatalog';

const withEntry = () => addImportedFiles(emptyCatalog(), '/photos', [
  { path: '/photos/a.ARW', name: 'a.ARW', size: 10, mtime_ms: 1 },
], 1000).catalog;

beforeEach(() => {
  vi.clearAllMocks(); m.native = true;
  m.invoke.mockImplementation(async (method: string) => method === 'catalog_db_load' ? null : undefined);
  m.storeRead.mockResolvedValue(null);
});

describe('sqlite catalogue port', () => {
  it('never migrates a stale JSON catalogue while checking a dirty draft', async () => {
    const port = createSqliteCatalogPort();
    m.invoke.mockResolvedValueOnce(withEntry());
    await port.load();
    m.storeRead.mockResolvedValue(withEntry());
    m.invoke.mockRejectedValueOnce(new Error('unavailable')).mockResolvedValueOnce(null);
    await expect(port.load('existing')).rejects.toThrow();
    await expect(port.load('existing')).rejects.toThrow();
    expect(port.supportsNativeQuery?.()).toBe(true);
    expect(m.storeRead).not.toHaveBeenCalled();
    expect(m.invoke.mock.calls.map(([method]) => method)).toEqual(Array(3).fill('catalog_db_load'));
  });

  it('returns the document the database produced', async () => {
    m.invoke.mockImplementation(async (method: string) => method === 'catalog_db_load' ? withEntry() : undefined);
    const catalog = await createSqliteCatalogPort().load();
    expect(catalog.entries).toHaveLength(1);
    expect(m.storeRead).not.toHaveBeenCalled();
  });

  it('assembles ordered snapshot pages before exposing the native catalog', async () => {
    const first = withEntry();
    const extra = { ...first.entries[0]!, name: 'b.DNG', path: '/photos/b.DNG' };
    m.invoke.mockResolvedValueOnce({ ...first, nextRow: 1 }).mockResolvedValueOnce({ entries: [extra], nextRow: null });
    const port = createSqliteCatalogPort();
    const catalog = await port.load();
    expect(catalog.entries.map(({ path }) => path)).toEqual(['/photos/a.ARW', '/photos/b.DNG']);
    expect(m.invoke.mock.calls).toEqual([
      ['catalog_db_load', { limit: 1000 }],
      ['catalog_db_load', { limit: 1000, afterRow: 1 }],
    ]);
    expect(port.supportsNativeQuery?.()).toBe(true);
  });

  it('migrates the JSON store into SQLite on first run', async () => {
    m.storeRead.mockResolvedValue(withEntry());
    const catalog = await createSqliteCatalogPort().load();
    expect(catalog.entries).toHaveLength(1);
    expect(m.invoke).toHaveBeenCalledWith('catalog_db_save', expect.objectContaining({ catalog: expect.anything() }));
  });

  it('offers native browsing only once this catalog exists in SQLite', async () => {
    const port = createSqliteCatalogPort();
    expect(port.supportsNativeQuery?.()).toBe(false);
    m.storeRead.mockResolvedValue(withEntry());
    m.invoke.mockRejectedValueOnce(new Error('load command unavailable'))
      .mockRejectedValueOnce(new Error('save command unavailable'));
    await port.load();
    expect(port.supportsNativeQuery?.()).toBe(false);
    await port.save(withEntry());
    expect(port.supportsNativeQuery?.()).toBe(true);
    m.native = false;
    expect(port.supportsNativeQuery?.()).toBe(false);
  });

  it('queries a page directly without loading the full catalog', async () => {
    const query = { folder: '/photos', ratingMin: 3 as const, collectionId: 'favorites', after: '/photos/A.ARW', limit: 50 };
    const entry = { ...withEntry().entries[0]!, rating: 3 };
    m.invoke.mockResolvedValue({ entries: [entry], nextCursor: entry.path });
    await expect(createSqliteCatalogPort().query(query)).resolves.toEqual({ entries: [entry], nextCursor: entry.path });
    expect(m.invoke).toHaveBeenCalledWith('catalog_db_query', { query });
    expect(m.invoke).toHaveBeenCalledTimes(1);
    expect(m.storeRead).not.toHaveBeenCalled();
  });

  it('queries and bounds the JSON catalog in the browser', async () => {
    m.native = false;
    const catalog = addImportedFiles(emptyCatalog(), '/Photos/Trip', ['b', 'c', 'a'].map((name) => ({
      path: `/Photos/Trip/${name}.ARW`, name: `${name}.ARW`, size: 1, mtime_ms: 1,
    })), 1000).catalog;
    catalog.entries = catalog.entries.map((entry) => ({ ...entry, rating: entry.name[0] === 'c' ? 0 : 3 }));
    catalog.collections.push({ id: 'favorites', name: 'Favorites', createdAt: 1000,
      paths: catalog.entries.map((entry) => entry.path.toLowerCase()) });
    m.storeRead.mockResolvedValue(catalog);
    const port = createSqliteCatalogPort();
    const query = { folder: '/PHOTOS', ratingMin: 3 as const, collectionId: 'favorites', limit: 1 };
    const first = await port.query(query);
    expect(first.entries.map((x) => x.name)).toEqual(['a.ARW']);
    expect(first.nextCursor).toBe('/Photos/Trip/a.ARW');
    const last = await port.query({ ...query, after: first.nextCursor! });
    expect(last.entries.map((x) => x.name)).toEqual(['b.ARW']);
    expect(last.nextCursor).toBeNull();
    await expect(port.query({ limit: 1001 })).rejects.toThrow(/limit/);
    expect(m.invoke).not.toHaveBeenCalled();
  });

  it('saves through the database command', async () => {
    await createSqliteCatalogPort().save(withEntry());
    expect(m.invoke).toHaveBeenCalledWith('catalog_db_save', expect.anything());
  });

  it('migrates a ten-thousand entry catalogue in one call', async () => {
    const files = Array.from({ length: 10_000 }, (_, i) => ({
      path: `/photos/${i}.ARW`, name: `${i}.ARW`, size: 10 + i, mtime_ms: i,
    }));
    m.storeRead.mockResolvedValue(addImportedFiles(emptyCatalog(), '/photos', files, 1000).catalog);
    const catalog = await createSqliteCatalogPort().load();
    expect(catalog.entries).toHaveLength(10_000);
    expect(m.invoke).toHaveBeenCalledWith('catalog_db_save', expect.anything());
  });

  it('uses the JSON store in the browser', async () => {
    m.native = false;
    await createSqliteCatalogPort().save(emptyCatalog());
    expect(m.storeWrite).toHaveBeenCalled();
    expect(m.invoke).not.toHaveBeenCalled();
  });

  it('persists incremental upserts and deletes when SQLite is active', async () => {
    m.invoke.mockImplementation(async (method: string) => method === 'catalog_db_load' ? withEntry() : undefined);
    const port = createSqliteCatalogPort();
    await port.load();
    const entry = { ...withEntry().entries[0]!, rating: 4 as const, flag: 'pick' as const };
    await port.upsertEntries?.([entry], 1234.9);
    expect(m.invoke).toHaveBeenCalledWith('catalog_db_upsert_entries', { entries: [entry], updatedAt: 1234 });
    await port.deleteEntries?.([entry.path], 5678);
    expect(m.invoke).toHaveBeenCalledWith('catalog_db_delete_entries', { paths: [entry.path], updatedAt: 5678 });
  });
});
