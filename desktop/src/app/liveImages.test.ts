import { afterEach, expect, it, vi } from 'vitest';
import { addImportedFiles, emptyCatalog } from '@shared/catalog';
import { inspect } from './liveImages';

const thumbnail = vi.hoisted(() => vi.fn());
vi.mock('../ports/host', () => ({ hostPort: () => ({ thumbnail }) }));

afterEach(() => vi.unstubAllGlobals());

it('reuses cull measurements only for the same file revision and skips unavailable sources', async () => {
  const path = '/photos/a.jpg';
  const { entries } = addImportedFiles(emptyCatalog(), '/photos',
    [{ path, name: 'a.jpg', size: 100, mtime_ms: 123 }], 1000).catalog;
  entries[0]!.capturedAt = '2026-01-01T00:00:00Z';
  entries[0]!.thumb = true;
  vi.stubGlobal('ImageData', class {});
  const ctx = {
    canvas: { width: 2, height: 1 }, drawImage: vi.fn(), putImageData: vi.fn(),
    getImageData: () => ({ data: new Uint8ClampedArray(160 * 160 * 4) }),
  };
  vi.stubGlobal('document', { createElement: () => ({ getContext: () => ctx }) });
  thumbnail.mockResolvedValue({ width: 2, height: 1, data: new Uint8Array(8) });
  const scan = (revision: string | null) => inspect(entries, new Map([[path, revision]]));
  const first = await scan('first');
  expect(first.items).toHaveLength(1);
  expect((await scan('first')).items[0]!.probe).toBe(first.items[0]!.probe);
  expect(thumbnail).toHaveBeenCalledTimes(1);
  expect((await scan('replacement')).items[0]!.probe).not.toBe(first.items[0]!.probe);
  expect(await scan(null)).toEqual({ items: [], skipped: [path] });
  expect(thumbnail).toHaveBeenCalledTimes(2);
});
