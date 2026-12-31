import { beforeEach, expect, it, vi } from 'vitest';
import { ALL_FEATURES } from '@shared/params';
import { newHole, newPair } from '@shared/pair';
import { encodeSidecar, newSidecar } from '@shared/sidecar';
import { StockCatalog } from '@shared/stocks';
import type * as PlatformModule from '../platform';
import { captureExportFrames, exportFrame, type SelectedExportFrame } from './exporter';
import { DEFAULT_RECIPES } from './recipes';
import { runBatch } from './batchRunner';

const io = vi.hoisted(() => ({
  key: vi.fn(), request: vi.fn(), pathExists: vi.fn(), sidecarLoad: vi.fn(), sidecarSnapshot: vi.fn(), pairLoad: vi.fn(),
}));
vi.mock('../ports/frameCache', () => ({ frameCache: () => ({ available: () => true, key: io.key }) }));
vi.mock('../ports/exportHost', () => ({ exportHostPort: () => ({
  endpoint: () => ({ request: io.request }), probe: async () => ({ width: 6000, height: 4000, metadata: {} }),
}) }));
vi.mock('../ports/packs', () => ({ packPort: () => ({ profileRoots: async () => [] }) }));
vi.mock('../platform', async (original) => ({
  ...await original<typeof PlatformModule>(), platform: () => ({ ...io, kind: 'tauri', ensureDir: async () => {}, log() {} }),
}));

const a = 'D:/photos/a.ARW';
const b = 'D:/photos/b.ARW';
const pairPath = 'D:/photos/pair.spektrapair';
const versions = new Map<string, string>();
const recipe = { ...DEFAULT_RECIPES[0]!, folder: { kind: 'fixed' as const, path: 'D:/out' }, existing: 'overwrite' as const };
const catalog = new StockCatalog([]);
const capture = (paths: string[], current: SelectedExportFrame | null = null) =>
  captureExportFrames(paths, current, catalog, ALL_FEATURES, false, undefined, undefined, undefined, undefined,
    { format: recipe.format, processVersions: [1, 2] });

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>(done => { resolve = done; });
  return { promise, resolve };
}

async function queued(path: string, current?: SelectedExportFrame) {
  const [item] = await capture([path], current);
  if (!item || 'error' in item) throw new Error(item?.error ?? 'Not queued');
  return item.frame;
}

beforeEach(() => {
  vi.resetAllMocks();
  versions.clear();
  // Model a native key with one fixed identity per set of source revisions.
  io.key.mockImplementation(async ({ sources }: { sources: string[] }) =>
    sources.some(path => versions.has(path)) ? 'b'.repeat(64) : 'a'.repeat(64));
  io.sidecarLoad.mockResolvedValue(null);
  io.sidecarSnapshot.mockResolvedValue({ raw: null, token: { stamp: 'editor' } });
  io.pathExists.mockResolvedValue(true);
  io.request.mockImplementation(async (_method, arg) => ({
    result: { path: arg.path, width: 3000, height: 2000, bytes: 1024 }, payload: new Uint8Array(),
  }));
});

it('binds each attempt to the actual suffix before dispatch', async () => {
  const frame = await queued(a);
  const names: string[] = [];
  io.pathExists.mockResolvedValue(false);
  io.request.mockRejectedValueOnce(Object.assign(new Error('lost race'), { code: 'destination_exists' }));
  const result = await exportFrame({ ...recipe, existing: 'addSuffix' }, frame, catalog, ['export_frame'], {
    beforeWrite: async ({ path }) => { expect(io.request).toHaveBeenCalledTimes(names.length); names.push(path); },
  });
  expect(names).toHaveLength(2);
  expect(names[0]).not.toBe(names[1]);
  expect(io.request.mock.calls.map(([, args]) => args.path)).toEqual(names);
  expect(result).toMatchObject({ kind: 'written', path: names[1] });
});

it.each(['changed', 'cancelled', 'unprotected'])('does not send a %s job after awaiting the reminder', async reason => {
  const frame = await queued(a);
  let stopped = false;
  const beforeWrite = vi.fn(async () => {
    if (reason === 'changed') versions.set(a, 'replaced');
    if (reason === 'cancelled') stopped = true;
    if (reason === 'unprotected') throw new Error('disk full');
  });
  const result = await exportFrame(recipe, frame, catalog, ['export_frame'], { beforeWrite, cancelled: () => stopped });
  expect(beforeWrite).toHaveBeenCalledOnce();
  expect(result.kind).toBe(stopped ? 'cancelled' : 'failed');
  expect(io.request).not.toHaveBeenCalled();
});

it('refuses a replaced untouched source on its own lane, even with an overwrite target', async () => {
  const rows = await capture([a, b]);
  const lane = { request: io.request };
  versions.set(b, 'same size and name, different file');
  const results = await Promise.all(rows.map(row => {
    if ('error' in row) throw new Error(row.error);
    return exportFrame(recipe, row.frame, catalog, ['export_frame'], { transport: lane });
  }));
  expect(results.map(result => result.kind)).toEqual(['written', 'failed']);
  expect(io.request.mock.calls.map(([, params]) => params.source_path)).toEqual([a]);
  const fresh = await queued(b);
  expect(await exportFrame(recipe, fresh, catalog, ['export_frame'])).toMatchObject({ kind: 'written' });
});

it('revalidates a queued photo after a slow first export on a single lane', async () => {
  const items = await capture([a, b]);
  const started = deferred();
  const finish = deferred();
  io.request.mockImplementationOnce(async (_method, arg) => {
    started.resolve();
    await finish.promise;
    return { result: { path: arg.path, width: 3000, height: 2000, bytes: 1024 }, payload: new Uint8Array() };
  });
  const task = runBatch({
    items, wantedWorkers: 1, beginLease: async () => 7, endLease: async () => {},
    pool: { maxWorkers: 1, available: () => false, ensure: vi.fn(), shutdown: vi.fn(), transport: vi.fn() },
    runOne: row => {
      if ('error' in row) throw new Error(row.error);
      return exportFrame(recipe, row.frame, catalog, ['export_frame']);
    },
  });
  await started.promise;
  versions.set(b, 'swapped while waiting');
  finish.resolve();
  expect((await task).results.map(outcome => outcome.kind)).toEqual(['written', 'failed']);
  expect(io.request).toHaveBeenCalledOnce();
});

it('preserves the confirmed recipe if the editor and disk recipe subsequently change', async () => {
  const draft = structuredClone(newSidecar());
  draft.raw._spkRevision = { stamp: 'editor' };
  draft.adjustments.exposure = 0.5;
  const row = await queued(a, { path: a, sidecar: draft, session: 'editor' });
  draft.adjustments.exposure = 1.5;
  io.sidecarLoad.mockResolvedValue(encodeSidecar(draft));
  io.sidecarSnapshot.mockResolvedValue({ raw: encodeSidecar(draft), token: { stamp: 'updated' } });
  expect(await exportFrame(recipe, row, catalog, ['export_frame'])).toMatchObject({ kind: 'written' });
  expect(io.request.mock.calls[0]?.[1].adjustments.exposure).toBe(0.5);
});

it.each(['previous', undefined])('stops a changed or unverifiable editor receipt (%s)', async stamp => {
  const draft = structuredClone(newSidecar());
  if (stamp) draft.raw._spkRevision = { stamp };
  expect(await capture([a], { path: a, sidecar: draft, session: 'editor' })).toMatchObject([{ error: expect.any(String) }]);
  expect(io.sidecarSnapshot).toHaveBeenCalledWith(a, 'preview');
  expect(io.request).not.toHaveBeenCalled();
});

it.each([a, b, pairPath])('checks both originals and the half-frame document if %s changed', async changed => {
  const pair = newPair('D:/photos');
  pair.left = newHole(a);
  pair.right = newHole(b);
  io.pairLoad.mockResolvedValue(pair);
  const row = await queued(pairPath);
  versions.set(changed, 'changed');
  expect(await exportFrame(recipe, row, catalog, ['export_frame', 'open_pair'])).toMatchObject({ kind: 'failed' });
  expect(io.request).not.toHaveBeenCalled();
});

it('checks again on a suffix retry and never sends the replacement', async () => {
  io.pathExists.mockResolvedValue(false);
  const row = await queued(b);
  io.request.mockImplementationOnce(() => {
    versions.set(b, 'changed');
    throw Object.assign(new Error('taken'), { code: 'destination_exists' });
  });
  expect(await exportFrame({ ...recipe, existing: 'addSuffix' }, row, catalog, ['export_frame'])).toMatchObject({ kind: 'failed' });
  expect(io.request).toHaveBeenCalledOnce();
});

it('cannot turn a missing or invalid native key into permission to write', async () => {
  io.key.mockResolvedValueOnce(null);
  expect(await capture([a])).toMatchObject([{ error: expect.any(String) }]);
  const row = await queued(b);
  io.key.mockRejectedValueOnce(new Error('missing file'));
  expect(await exportFrame(recipe, row, catalog, ['export_frame'])).toMatchObject({ kind: 'failed' });
  expect(io.request).not.toHaveBeenCalled();
});

it('observes a stop during the final check before sending anything', async () => {
  const row = await queued(b);
  let stopped = false;
  io.key.mockImplementationOnce(async () => { stopped = true; return 'a'.repeat(64); });
  expect(await exportFrame(recipe, row, catalog, ['export_frame'], { cancelled: () => stopped })).toMatchObject({ kind: 'cancelled' });
  expect(io.request).not.toHaveBeenCalled();
});
