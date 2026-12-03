import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CATALOG_STORE_AREA, CATALOG_STORE_NAME, emptyCatalog } from '@shared/catalog';

const m = vi.hoisted(() => ({
  storeRead: vi.fn(), storeWrite: vi.fn(),
  thumbSave: vi.fn(), thumbRead: vi.fn(), thumbRemove: vi.fn(),
}));
vi.mock('../platform', () => ({ platform: () => ({
  storeRead: m.storeRead, storeWrite: m.storeWrite,
  catalogThumbSave: m.thumbSave, catalogThumbRead: m.thumbRead, catalogThumbRemove: m.thumbRemove,
}) }));
import { catalogPort } from './catalog';

beforeEach(() => vi.clearAllMocks());

describe('catalogue port', () => {
  it('loads an empty catalogue when nothing was stored', async () => {
    m.storeRead.mockResolvedValue(null);
    expect(await catalogPort().load()).toEqual(emptyCatalog());
  });

  it('writes the catalogue to the library store entry', async () => {
    await catalogPort().save(emptyCatalog());
    expect(m.storeWrite).toHaveBeenCalledWith(CATALOG_STORE_AREA, CATALOG_STORE_NAME, expect.objectContaining({ entries: [] }));
  });

  it('passes the cached previews through', async () => {
    m.thumbRead.mockResolvedValue('abc');
    expect(await catalogPort().thumbRead('/a.ARW')).toBe('abc');
    await catalogPort().thumbSave('/a.ARW', new Uint8Array([1]));
    await catalogPort().thumbRemove('/a.ARW');
    expect(m.thumbSave).toHaveBeenCalledWith('/a.ARW', new Uint8Array([1]));
    expect(m.thumbRemove).toHaveBeenCalledWith('/a.ARW');
  });
});