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
  it('returns the document the database produced', async () => {
    m.invoke.mockImplementation(async (method: string) => method === 'catalog_db_load' ? withEntry() : undefined);
    const catalog = await createSqliteCatalogPort().load();
    expect(catalog.entries).toHaveLength(1);
    expect(m.storeRead).not.toHaveBeenCalled();
  });

  it('migrates the JSON store into SQLite on first run', async () => {
    m.storeRead.mockResolvedValue(withEntry());
    const catalog = await createSqliteCatalogPort().load();
    expect(catalog.entries).toHaveLength(1);
    expect(m.invoke).toHaveBeenCalledWith('catalog_db_save', expect.objectContaining({ catalog: expect.anything() }));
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
});
